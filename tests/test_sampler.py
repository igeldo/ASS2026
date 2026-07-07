"""Tests for the sampler + latest state: a successful cycle, freshness ageing, and graceful
degradation when a source fails (§2, §11). The injected clock lets us age time instantly."""

from datetime import timedelta

from PIL import Image

from pathlib import Path

from solar.adapters.base import EnvironmentSensor
from solar.adapters.simulated import SimulatedCamera, SimulatedClassifier, SimulatedSensor
from solar.clock import ManualClock
from solar.config import (
    ApiConfig,
    Config,
    DemoConfig,
    LocationConfig,
    PanelConfig,
    RecommendationConfig,
    SamplingConfig,
)
from solar.errors import SensorError
from solar.domain.models import EnvReading, Freshness, Mode, RiskLevel, YieldPriority
from solar.sampler import Sampler
from solar.state import LatestState

ENV_THRESHOLD = timedelta(seconds=15)
SKY_THRESHOLD = timedelta(seconds=180)


def make_config() -> Config:
    return Config(
        mode=Mode.DEMO,
        location=LocationConfig(latitude=50.94, longitude=6.96),
        sampling=SamplingConfig(bme680_seconds=5.0, ml_seconds=60.0),
        panel=PanelConfig(fixed_azimuth=180.0, min_tilt=0.0, max_tilt=90.0),
        recommendation=RecommendationConfig(default_yield_priority=YieldPriority.SAFETY),
        api=ApiConfig(host="127.0.0.1", port=8000),
        demo=DemoConfig(images_dir=Path("demo/scenarios/images")),
    )


def bright_image() -> Image.Image:
    return Image.new("RGB", (16, 16), (220, 220, 220))


def reading(pressure: float) -> EnvReading:
    return EnvReading(temperature_c=20.0, humidity_pct=50.0, pressure_hpa=pressure,
                      gas_resistance_ohms=50000.0)


def build(clock: ManualClock, sensor: EnvironmentSensor) -> Sampler:
    state = LatestState(Mode.DEMO, ENV_THRESHOLD, SKY_THRESHOLD)
    camera = SimulatedCamera(bright_image())
    return Sampler(make_config(), clock, sensor, camera, SimulatedClassifier(), state)


def test_successful_cycle_populates_state(clock: ManualClock) -> None:
    sensor = SimulatedSensor(reading(1015.0))
    sampler = build(clock, sensor)
    sampler.cycle()

    state = sampler.state
    assert state.sun.freshness(clock.now()) is Freshness.OK
    assert state.environment.freshness(clock.now()) is Freshness.OK
    assert state.sky.value is not None
    assert state.environment.value == reading(1015.0)


def test_value_ages_into_stale(clock: ManualClock) -> None:
    sampler = build(clock, SimulatedSensor(reading(1015.0)))
    sampler.sample_environment()
    assert sampler.state.environment.freshness(clock.now()) is Freshness.OK
    clock.advance(seconds=ENV_THRESHOLD.total_seconds() + 1)
    assert sampler.state.environment.freshness(clock.now()) is Freshness.STALE


class FailingSensor(EnvironmentSensor):
    def read(self) -> EnvReading:
        raise SensorError("bus error")


def test_sensor_failure_degrades_without_crashing(clock: ManualClock) -> None:
    sampler = build(clock, FailingSensor())
    sampler.cycle()  # must not raise even though the sensor fails
    assert sampler.state.environment.failure_count == 1
    assert sampler.state.environment.freshness(clock.now()) is Freshness.UNAVAILABLE
    # Sky and sun still succeeded — one failing source doesn't block the others.
    assert sampler.state.sky.value is not None
    assert sampler.state.sun.value is not None


def test_risk_is_unknown_when_environment_unavailable(clock: ManualClock) -> None:
    sampler = build(clock, FailingSensor())
    sampler.cycle()
    assert sampler.state.risk(clock.now()).level is RiskLevel.UNKNOWN


def test_risk_blind_when_sensor_goes_stale_despite_window_data(clock: ManualClock) -> None:
    # Build a dense falling-pressure trend, then let the sensor age out: risk must go UNKNOWN,
    # not keep reporting a confident level from stale window data (§11).
    sensor = SimulatedSensor(reading(1015.0))
    sampler = build(clock, sensor)
    steps = int((35 * 60) / 5)  # ~35 min of readings, every 5 s (the default cadence)
    for i in range(steps + 1):
        sensor.set_current(reading(1015.0 - i * 0.01))  # gentle, steady fall
        sampler.sample_environment()
        clock.advance(seconds=5)
    assert sampler.state.risk(clock.now()).level is not RiskLevel.UNKNOWN  # fresh → real level
    clock.advance(seconds=ENV_THRESHOLD.total_seconds() + 1)
    assert sampler.state.risk(clock.now()).level is RiskLevel.UNKNOWN      # aged → blind
