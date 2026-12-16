"""One-shot: can we get a token and see 2019Q1 via the Fannie Mae API?"""

from loansight.config import get_settings
from loansight.fannie_api import FannieMaeApiSource

cfg = get_settings()
src = FannieMaeApiSource(cfg)
files = src.list_files()
for f in files:
    print("found:", f.name, "| quarter:", f.quarter, "| version:", f.version, "| size:", f.size_bytes)
if files:
    url = src.signed_url(files[0].name)
    print("signed link OK, host:", url.split("/")[2], "| length:", len(url))
else:
    print("NO FILES LISTED")
