"""Which Piper model KAZ uses: a downloaded one first, then the one bundled with the Windows build."""
from app.audio import tts


def test_voice_path_prefers_download_then_bundle(monkeypatch, tmp_path):
    data, bundled = tmp_path / "data", tmp_path / "bundle"
    monkeypatch.setattr(tts, "DATA_DIR", data)
    monkeypatch.setattr(tts, "BUNDLED_VOICES", bundled)
    assert tts.voice_path("en_GB-cori-medium") == data / "voices" / "en_GB-cori-medium.onnx"   # nowhere: download target
    bundled.mkdir()
    (bundled / "en_GB-cori-medium.onnx").touch()
    assert tts.voice_path("en_GB-cori-medium.onnx") == bundled / "en_GB-cori-medium.onnx"
    (data / "voices").mkdir(parents=True)
    (data / "voices" / "en_GB-cori-medium.onnx").touch()
    assert tts.voice_path("en_GB-cori-medium") == data / "voices" / "en_GB-cori-medium.onnx"
