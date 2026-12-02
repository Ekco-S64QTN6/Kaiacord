"""The Discord voice stack must use the patched libsodium without [voice]'s stale cap."""
from importlib.util import find_spec
from pathlib import Path


def _requirements():
    return [
        line.strip() for line in Path("requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def test_discord_voice_requirements_do_not_reintroduce_vulnerable_pynacl_cap():
    requirements = _requirements()

    assert "discord.py==2.7.1" in requirements  # no [voice] extra
    assert "PyNaCl>=1.6.2" in requirements
    assert "davey>=0.1.6,<0.2" in requirements
    assert not any(line.lower().startswith("discord.py[") for line in requirements)


def test_voice_crypto_packages_are_importable_without_the_discord_voice_extra():
    assert find_spec("discord") is not None
    assert find_spec("nacl") is not None
    assert find_spec("davey") is not None


def test_discord_py_drives_the_key_api_of_the_installed_davey():
    """From davey 0.2 a session switches keys only through prepare_transition and execute_transition. A
    discord.py that does not call them sends every frame under a key no listener holds: silence, no error."""
    import davey

    steps = [name for name in ("prepare_transition", "execute_transition") if hasattr(davey.DaveSession, name)]
    package = Path(find_spec("discord").origin).parent
    source = "".join((package / name).read_text(encoding="utf-8") for name in ("gateway.py", "voice_state.py"))
    missing = [name for name in steps if f".dave_session.{name}(" not in source]
    assert not missing, f"discord.py never calls {missing}; davey {davey.__version__} would play silence"
