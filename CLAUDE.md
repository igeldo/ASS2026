# CLAUDE.md — Solar Orientation Assistant

Solar-panel orientation assistant on a Raspberry Pi 4. Computes the sun's angle from
location + time, evaluates clouds from a camera with an ML model, reads a BME680
(Adafruit 3660) for storm/risk warning, and serves an angle recommendation + risk
assessment over a REST API. The author must own
and understand every line. See REQUIREMENTS.md for scope.

## Author context
- Java background, learning Python. Understandability beats feature count: prefer fewer
  lines, lower complexity, readable code over a richer solution. Doing less is fine.
- No clever/magic Python (metaclasses, decorator stacks, dense comprehensions). Simple,
  not sloppy.
- Don't add features, abstractions, or dependencies that weren't asked for — propose first.

## Hard requirements
- REST API for all outputs. Real ML model running on the Pi (not a chatbot / pasted code).
- pytest tests, type hints (clean mypy), stdlib `logging` (not print). English everywhere.

## Settled scope
- Advisory only — recommend an angle; don't move the panel.
- AI: pretrained, Pi-friendly model (TensorFlow Lite), output adapted. No custom training.
- View = the REST/JSON responses. No web dashboard.

## Teaching textbook
The project keeps a self-study textbook that
assumes Java knowledge but no Python, explains
every term on first use, walks through code line by line, ends with a glossary, and uses
four recurring callout boxes:
- 🔑 **Term** — explains a technical word before it is used.
- ☕ **From Java** — a bridge to the equivalent Java idea.
- 🐍 **Pythonic** — how an experienced Python developer would see it.
- ⚠️ **Pitfall** — a common trap or misunderstanding.

## How to work on this project
- When you introduce a non-trivial Python concept (dataclass, ABC, context manager,
  Pydantic model, decorator), add a one-line note on what it does and a reference to the
  relevant textbook section.
- This is a requirements-driven project: if something is unclear, ask before building.
  See REQUIREMENTS.md for the agreed scope.
