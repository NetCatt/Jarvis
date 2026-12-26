import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from dotenv import load_dotenv

load_dotenv(os.path.join(ROOT, ".env"))


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python scripts/import_youtube.py <path to Google Takeout folder or .zip>")
        sys.exit(1)
    from tools.youtube_profile import import_youtube_takeout
    print(import_youtube_takeout(sys.argv[1]))


if __name__ == "__main__":
    main()
