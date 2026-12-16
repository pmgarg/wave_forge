import sys
sys.path.insert(0, "/home/user/wave_forge/host")
from wf import packsdk
# 1) billion laughs / DOCTYPE
bl = b'<?xml version="1.0"?><!DOCTYPE E [<!ENTITY a "AAAA"><!ENTITY b "&a;&a;">]><EDKSYSTEM><SYSTEMINFO NAME="&b;"/></EDKSYSTEM>'
try:
    packsdk.parse_hwh(bl); print("XXE/DOCTYPE: ACCEPTED (BAD)")
except packsdk.ImportFailure as e: print("DOCTYPE refused:", str(e)[:60])
# 2) external entity file read
ee = b'<?xml version="1.0"?><!DOCTYPE E [<!ENTITY x SYSTEM "file:///etc/passwd">]><EDKSYSTEM><SYSTEMINFO NAME="&x;"/></EDKSYSTEM>'
try:
    packsdk.parse_hwh(ee); print("XXE ext entity: ACCEPTED (BAD)")
except packsdk.ImportFailure as e: print("ext entity refused:", str(e)[:60])
