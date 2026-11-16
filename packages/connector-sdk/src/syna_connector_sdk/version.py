"""SDK version and the compatibility rule between a connector and the running SDK."""

__version__ = "0.1.0"

SDK_VERSION = __version__


def _parse(version: str) -> tuple[int, int]:
    parts = version.strip().split(".")
    try:
        return int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
    except ValueError as exc:
        raise ValueError(
            f"Invalid SDK version {version!r}: expected 'major.minor' or 'major.minor.patch'"
        ) from exc


def is_compatible(target: str, running: str = SDK_VERSION) -> bool:
    """Tell whether a connector built for SDK ``target`` can run on SDK ``running``.

    The major version must match and the connector must not target a newer minor than the one
    running. Before 1.0 a minor release may break the interface, so the minor must match too.
    Patch releases never matter.
    """
    try:
        target_major, target_minor = _parse(target)
    except ValueError:
        return False
    major, minor = _parse(running)
    if target_major != major:
        return False
    if major == 0:
        return target_minor == minor
    return target_minor <= minor
