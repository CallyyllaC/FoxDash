from __future__ import annotations

import unittest

from foxdash_lite.psa_protocol import clean_response_lines, extract_hex_frames, reassemble_isotp_raw_header

# Real 21CB8001 response recorded 2026-07-03 19:39:02 (psa_raw_blocks_20260703_193859).
RECORDED_21CB = (
    "688102761FF03260000\r6882104100307EA05C5\r688225C003680000503\r"
    "68823AC009803140029\r68824002900016B03E9\r688250050027838\r\r>"
)
RECORDED_BODY = "0326000004100307EA05C55C003680000503AC009803140029002900016B03E90050027838"


def _frames(raw: str) -> list[str]:
    return extract_hex_frames(clean_response_lines(raw))


class IsoTpIntegrityTests(unittest.TestCase):
    def test_recorded_response_reassembles(self) -> None:
        parsed = reassemble_isotp_raw_header(_frames(RECORDED_21CB))
        self.assertEqual(parsed.parse_status, "ok")
        self.assertEqual(parsed.body_hex, RECORDED_BODY)
        self.assertEqual(len(parsed.body or b""), 37)

    def test_lost_consecutive_frame_is_rejected_not_shifted(self) -> None:
        frames = _frames(RECORDED_21CB)
        del frames[2]  # CAN frame with sequence number 2 never arrived
        parsed = reassemble_isotp_raw_header(frames)
        # The previous parser returned "ok" and a body whose later bytes
        # (DPF pressure, regen counters ...) were shifted by seven bytes.
        self.assertIsNone(parsed.body)
        self.assertIn("sequence error", parsed.parse_status)

    def test_repeated_frame_is_rejected(self) -> None:
        frames = _frames(RECORDED_21CB)
        frames.insert(3, frames[2])
        parsed = reassemble_isotp_raw_header(frames)
        self.assertIsNone(parsed.body)
        self.assertIn("sequence error", parsed.parse_status)

    def test_truncated_response_is_rejected(self) -> None:
        frames = _frames(RECORDED_21CB)[:-1]  # timeout before the last frame
        parsed = reassemble_isotp_raw_header(frames)
        self.assertIsNone(parsed.body)
        self.assertIn("incomplete", parsed.parse_status)
        self.assertTrue(parsed.payload_hex)  # partial bytes kept for the raw log

    def test_consecutive_frame_without_first_frame_is_rejected(self) -> None:
        parsed = reassemble_isotp_raw_header(_frames(RECORDED_21CB)[1:])
        self.assertIsNone(parsed.body)

    def test_second_response_after_complete_one_is_rejected(self) -> None:
        frames = _frames(RECORDED_21CB) + ["6880361FF00"]
        parsed = reassemble_isotp_raw_header(frames)
        self.assertIsNone(parsed.body)

    def test_single_frame_shorter_than_declared_is_rejected(self) -> None:
        parsed = reassemble_isotp_raw_header(["6880561FF01"])
        self.assertIsNone(parsed.body)

    def test_valid_single_frame(self) -> None:
        parsed = reassemble_isotp_raw_header(["6880461FF0102"])
        self.assertEqual(parsed.parse_status, "ok")
        self.assertEqual(parsed.body, bytes.fromhex("0102"))

    def test_sequence_numbers_wrap_after_fifteen(self) -> None:
        length = 6 + 7 * 16  # FF carries 6 payload bytes, then 16 CFs of 7 bytes
        frames = [f"68810{length:02X}61FF" + "00" * 4]
        for index in range(1, 17):
            frames.append("688" + f"2{index & 0x0F:X}" + "11" * 7)
        parsed = reassemble_isotp_raw_header(frames)
        self.assertEqual(parsed.parse_status, "ok")
        self.assertEqual(len(parsed.body or b""), length - 2)


if __name__ == "__main__":
    unittest.main()
