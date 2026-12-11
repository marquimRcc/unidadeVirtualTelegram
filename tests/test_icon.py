import unittest

from televault.icon import create_app_icon


class AppIconTest(unittest.TestCase):
    def test_icon_renders_at_requested_sizes_with_transparent_corners(self):
        for size in (16, 32, 64, 128):
            with self.subTest(size=size):
                icon = create_app_icon(size)
                self.assertEqual(icon.size, (size, size))
                self.assertEqual(icon.mode, "RGBA")
                self.assertLess(icon.getpixel((0, 0))[3], 10)
                self.assertEqual(icon.getpixel((size // 5, size // 2))[:3], (103, 93, 224))
if __name__ == "__main__":
    unittest.main()
