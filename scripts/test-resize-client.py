#!/usr/bin/env python3
"""Exercise the total-memory client without starting a guest."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import Mock, patch

resize = runpy.run_path(str(Path(__file__).with_name("resize-memory.py")))["resize"]
BOOT = {"mem_size_mib": 2048}


def pool(target, plugged):
    return dict(block_size_mib=2, total_size_mib=6144,
                requested_size_mib=target, plugged_size_mib=plugged)


class ResizeTests(unittest.TestCase):
    def test_floor_ceiling_alignment(self):
        for invalid in (2046, 2049, 8194):
            with patch.dict(resize.__globals__, request=Mock(side_effect=[BOOT, pool(0, 0)])):
                with self.assertRaises(ValueError):
                    resize("api", invalid)

    def test_bidirectional(self):
        for old, new in ((0, 6144), (6144, 2048), (2048, 0)):
            responses = [BOOT, pool(old, old), None, pool(new, old), pool(new, new)]
            send = Mock(side_effect=responses)
            with patch.dict(resize.__globals__, request=send):
                result, rc = resize("api", new + 2048, 1)
                send.assert_any_call("api", "/hotplug/memory", {"requested_size_mib": new})
                self.assertEqual((rc, result["status"], result["plugged_total_mib"]), (0, "settled", new + 2048))

    def test_pending_and_superseded(self):
        pending = pool(0, 1024)
        with patch.dict(resize.__globals__, request=Mock(side_effect=[BOOT, pending, pending])):
            result, rc = resize("api", 2048, .001)
            self.assertEqual((rc, result["plugged_total_mib"], result["status"]), (3, 3072, "shrinking"))
        with patch.dict(resize.__globals__, request=Mock(side_effect=[BOOT, pending, pool(4096, 1024)])):
            result, rc = resize("api", wait=1)
            self.assertEqual((rc, result["requested_mib"]), (4, 6144))


if __name__ == "__main__":
    unittest.main()
