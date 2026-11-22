"""Run the same 5 MP synthetic workload on Mac or the Windows pilot PC."""

import argparse
from collections import Counter
import json
from pathlib import Path
import platform
from time import process_time

import cv2
import numpy as np

from .inspector import Inspector
from .tests.fixtures import config, frame


def run(width, iterations):
    cv2.setNumThreads(1)
    fixtures = (
        frame(rotation=4, shift=(18, -15), gain=.7, bias=32, noise=6, full=True),
        frame(missing=("damper_1",), full=True),
        frame(missing=("damper_2",), full=True),
        frame(missing=("label",), full=True),
        frame(offset={"label": (13, 2)}, full=True),
    )
    inspector = Inspector(config(width), frame(full=True), Path("."))
    case_names = ("rotated_lit_noisy_ok", "missing_damper_1", "missing_damper_2", "missing_label", "shifted_label")
    expectations = (("OK", None, None), ("NG", "damper_1", "missing"), ("NG", "damper_2", "missing"),
                    ("NG", "label", "missing"), ("NG", "label", "misplaced"))
    cases = {}
    for name, image, expectation in zip(case_names, fixtures, expectations):
        finding = inspector.inspect(image)
        decision, item, state = expectation
        if finding["decision"] != decision or (item and finding["items"][item]["status"] != state):
            raise ValueError(f"synthetic case {name} diverged at working width {width}")
        cases[name] = {"decision": decision, "item": item, "status": state}
    for index in range(25):
        inspector.inspect(fixtures[index % len(fixtures)])
    elapsed, decisions = [], Counter()
    start = process_time()
    for index in range(iterations):
        result = inspector.inspect(fixtures[index % len(fixtures)])
        elapsed.append(result["timing_ms"])
        decisions[result["decision"]] += 1
    cpu_ms = (process_time() - start) * 1000
    aligner = inspector.aligner
    arrays = (aligner.reference, aligner.gray, aligner.aligned,
              *(item for matcher in [*aligner.matchers, *(item[0] for item in inspector.items.values())]
                for item in (matcher.template, matcher.result)))
    return {"platform": platform.platform(), "opencv": cv2.__version__, "requested_opencv_threads": 1,
            "backend_reported_threads": cv2.getNumThreads(),
            "frames": iterations, "input_shape": list(fixtures[0].shape), "working_shape": list(aligner.gray.shape),
            "decisions": dict(decisions), "synthetic_cases": cases, "cpu_ms_per_call": round(cpu_ms / iterations, 3),
            "ms": {f"p{p}": round(float(np.percentile(elapsed, p)), 3) for p in (50, 90, 95, 99, 100)},
            "over_100_ms": sum(value >= 100 for value in elapsed),
            "reference_work_search_buffers_bytes": sum(array.nbytes for array in arrays)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--working-width", choices=(960, 1224, 2448), type=int, default=1224)
    parser.add_argument("--iterations", type=int, default=240)
    args = parser.parse_args(argv)
    if not 20 <= args.iterations <= 10000:
        parser.error("iterations must be between 20 and 10000")
    print(json.dumps(run(args.working_width, args.iterations), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
