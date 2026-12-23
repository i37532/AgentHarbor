import json
import unittest

from reader import decode_key
from writer import encode_key


class KeyTests(unittest.TestCase):
    def test_round_trip(self):
        for key in [("订单|列表", "强|A", 0), ("A", "B|C", 27), ("[异步]", "甲\n乙", 57)]:
            value = encode_key(*key)
            self.assertEqual(json.loads(value), list(key))
            self.assertEqual(decode_key(value), key)
        self.assertIn("订单", encode_key("订单|列表", "dev", 3))

    def test_collisions(self):
        self.assertNotEqual(encode_key("a|b", "c", 2), encode_key("a", "b|c", 2))

    def test_backward_compatibility(self):
        self.assertEqual(decode_key("case|full|002"), ("case", "full", 2))
        self.assertEqual(decode_key('["a|b", "prod", 7]'), ("a|b", "prod", 7))


if __name__ == "__main__":
    unittest.main()
