import uuid

import numpy as np
import pytest

from backend.agents.directives import StreamSegmenter, validate_directive
from backend.facial_animation.visemes import ARKIT_CURVES, ipa_to_visemes, lipsync
from backend.websocket.protocol import BinaryKind, HEADER_SIZE, MsgType, envelope, pack_binary, parse_envelope, unpack_binary


def test_binary_roundtrip():
    sid = uuid.uuid4()
    buf = pack_binary(BinaryKind.TTS_AUDIO, sid, 7, b"\x01\x02", stream_id=3, last=True, ts_ms=123)
    assert HEADER_SIZE == 36
    fr = unpack_binary(buf)
    assert (fr.kind, fr.seq, fr.stream_id, fr.last, fr.ts_ms, fr.session_id, fr.payload) == \
        (BinaryKind.TTS_AUDIO, 7, 3, True, 123, sid, b"\x01\x02")


def test_binary_rejects_garbage():
    with pytest.raises(ValueError):
        unpack_binary(b"nope" * 20)


def test_envelope_has_required_fields():
    m = parse_envelope(envelope(MsgType.STATE, uuid.uuid4(), 5, {"state": "idle"}))
    assert {"type", "session_id", "seq", "ts", "data"} <= m.keys()


def test_segmenter_directives_and_sentences():
    s = StreamSegmenter()
    ev = []
    for tok in ["[[expre", "ssion=curious]] [[gesture=wave]] [[gesture=rm_rf]]", "Hello there, nice to meet you. ",
                "How can I help", " today?"]:
        ev += s.feed(tok)
    ev += s.flush()
    assert ("expression", "curious") in ev and ("gesture", "wave") in ev
    assert not any(v == "rm_rf" for _, v in ev)
    sents = [v for k, v in ev if k == "sentence"]
    assert sents == ["Hello there, nice to meet you.", "How can I help today?"]


def test_validate_directive():
    assert validate_directive("expression", "Excited") == "excited"
    assert validate_directive("gesture", "console_cmd") is None


def test_ipa_to_visemes():
    assert ipa_to_visemes("həlˈoʊ") == ["hh", "E", "nn", "oh", "ou"]
    assert ipa_to_visemes("həlˈO") == ["hh", "E", "nn", "oh", "ou"]  # Kokoro diphthong letter
    assert ipa_to_visemes("mˈI") == ["PP", "aa", "ih"]
    assert ipa_to_visemes("mɑm")[0] == "PP"


def test_lipsync_shapes_and_silence():
    sr = 24000
    t = np.arange(sr) / sr
    audio = np.concatenate([np.zeros(sr // 2), 0.3 * np.sin(2 * np.pi * 220 * t) * (np.sin(2 * np.pi * 4 * t) > 0),
                            np.zeros(sr // 2)]).astype(np.float32)
    vis, curves = lipsync(audio, sr, ipa="həlˈoʊ wˈɜːld")
    assert curves["names"] == ARKIT_CURVES
    frames = np.array(curves["frames"])
    assert frames.shape == (int(np.ceil(2.0 * 60)), len(ARKIT_CURVES))
    jaw = frames[:, ARKIT_CURVES.index("jawOpen")]
    assert jaw[:25].max() < 0.02  # mouth closed during leading silence
    assert jaw[40:80].max() > 0.1  # opens during speech
    assert np.abs(np.diff(jaw)).max() < 0.2  # smoothed: no snapping
    vis2, _ = lipsync(audio, sr, ipa=None)  # audio-only fallback
    assert any(v["v"] != "sil" for v in vis2)


def test_segments_from_durations_and_bilabial_seal():
    from backend.facial_animation.visemes import segments_from_durations
    vocab = {c: i for i, c in enumerate(" ˈbɑmæp")}
    ph = "bˈɑb mˈæp"
    durs = [10, 2, 1, 6, 2, 1, 3, 1, 6, 3, 4]  # BOS + 9 symbols + EOS
    segs = segments_from_durations(ph, durs, vocab, shift_frames=3)
    assert [c for _, _, c in segs] == ["b", "ɑ", "b", " ", "m", "æ", "p"]
    assert abs(segs[0][0] - 7 * 0.025) < 1e-9            # BOS minus onset shift
    assert abs(segs[1][0] - 9 * 0.025) < 1e-9            # stress mark time folds into the vowel
    sr = 24000
    audio = (0.2 * np.sin(np.arange(int(sr * 1.2)) * 0.05)).astype(np.float32)
    _, curves = lipsync(audio, sr, segments=segs, lead_s=0.0)
    f = np.array(curves["frames"]); n = curves["names"]
    jaw, press = f[:, n.index("jawOpen")], f[:, n.index("mouthPressLeft")]
    for s, e, c in segs:
        sl = slice(int(s * 60), int(np.ceil(e * 60)))
        if c in "bmp":
            assert (jaw[sl] <= 0.05).any() and (press[sl] >= 0.5).any(), c
        if c in "ɑæ":
            assert jaw[sl].max() > 0.3, c
