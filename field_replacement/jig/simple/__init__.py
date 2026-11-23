"""V60 simple jig-cover checker.

vision.py  : per-frame pixels -> Observation (pure, ~20 ms on i5-7300U)
cycle.py   : Observation stream -> product cycles OK / NG / INCOMPLETE (pure, no I/O)
station.py : registered references (anchor templates, open/cover recess patches)
exposure.py: camera exposure/gain controller for changing site lighting (pure)

Nothing here imports the V49-V53 checker pipeline (tracking, product_zone, ...).
"""

REVISION = 'simple_v60_exposure_040'
