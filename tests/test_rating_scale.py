"""The page and the analysis must agree on when the written rating definitions start."""
import re
from pathlib import Path

from analysis.tracker_analysis.insights import RATING_SCALE_SINCE


def test_page_and_analysis_use_the_same_date():
    page = (Path(__file__).resolve().parents[1] / "static" / "index.html").read_text()
    assert re.search(r"const RATING_SCALE_SINCE = '([^']+)'", page).group(1) == RATING_SCALE_SINCE
