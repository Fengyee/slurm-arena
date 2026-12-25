"""Which GPU a site's gres name means, and how fast it is next to an A100.

Sites spell models their own way (a100, nvidia_a100, a100-sxm4-80gb, ...), so
names are stripped to letters and digits and matched against patterns.
"""

from __future__ import annotations

import math
import re
from functools import lru_cache

# (pattern, peak dense FP16 TFLOPS, memory bandwidth in GB/s), first match wins.
# From vendor datasheets and architecture whitepapers, 2026-12. NVIDIA often
# quotes twice the dense figure ("with sparsity"); these are dense. Cards
# without tensor cores get their best of FP32 and native FP16. AMD MI250 and
# MI250X are per die, which is how Slurm usually counts them.
SPECS = [(re.compile(p), flops, bandwidth) for p, flops, bandwidth in (
    (r"b300", 2250, 8000), (r"g?b200", 2250, 8000),
    (r"gh200", 990, 4000), (r"h200", 989.5, 4800),
    (r"h100.*nvl", 835.5, 3900), (r"h100.*pcie", 756.5, 2000), (r"h100", 989.5, 3350),
    (r"mi325", 1307.4, 6000), (r"mi300x", 1307.4, 5300), (r"mi300", 980.6, 5300),
    (r"mi250x", 191.5, 1638), (r"mi250", 181, 1638), (r"mi210", 181, 1638), (r"mi100", 184.6, 1229),
    (r"(rtx)?(pro)?6000(bw|blackwell).*(mq|maxq)", 438.9, 1792),
    (r"pro6000|6000(bw|blackwell)", 503.8, 1792),
    (r"a100.*80g", 312, 2039), (r"a100", 312, 1555),
    (r"l40s", 362, 864), (r"l40", 181, 864), (r"l4$", 121, 300),
    (r"6000ada", 364, 960), (r"5000ada", 261.1, 576), (r"4500ada", 158.5, 432), (r"4000ada", 106.9, 360),
    (r"5090", 419, 1792), (r"4090", 330.3, 1008), (r"4080", 194.9, 717),
    (r"3090ti", 160, 1008), (r"3090", 142, 936), (r"3080ti", 136.4, 912), (r"3080", 119, 760), (r"3070", 81.3, 448),
    (r"a6000", 154.8, 768), (r"a5500", 136.4, 768), (r"a5000", 111.1, 768), (r"a4500", 94.6, 640), (r"a4000", 76.7, 448),
    (r"a40$|a40(pcie|48)", 149.7, 696), (r"a30", 165, 933), (r"a10$|a10(g|24)", 125, 600), (r"a16", 17.9, 200), (r"a2$", 18, 200),
    (r"v100s", 130, 1134), (r"v100.*pcie", 112, 900), (r"v100", 125, 900),
    (r"titanrtx|rtx8000|rtx6000", 130.5, 672), (r"titanv", 110, 653),
    (r"2080ti", 107.6, 616), (r"2080super", 89.2, 496), (r"2080", 80.5, 448), (r"t4$", 65, 320),
    (r"p100", 18.7, 732), (r"titanxp$", 12.2, 548), (r"titanx(p|pascal)", 11, 480),
    (r"1080ti", 11.3, 484), (r"p6000", 12.6, 432), (r"p40", 12, 346), (r"1080", 8.9, 320), (r"p4$", 5.5, 192),
    (r"titanx", 6.6, 336.5), (r"k80", 4.4, 240),
)]
A100 = (312, 1555)

# Tiers by weight, best first. The page names and colors them.
TIERS = [{"name": "mythic", "min": 1.6}, {"name": "legendary", "min": 0.6}, {"name": "epic", "min": 0.42},
         {"name": "rare", "min": 0.2}, {"name": "common", "min": 0}]
COMMON_BELOW = 0.2
UNKNOWN = 1.0


@lru_cache(maxsize=None)
def _rated(model: str) -> float | None:
    name = re.sub(r"[^a-z0-9]", "", model.lower())
    for pattern, flops, bandwidth in SPECS:
        if pattern.search(name):
            whole = math.sqrt(flops / A100[0] * bandwidth / A100[1])
            # A MIG slice such as a100_3g.20gb is 3 of 7 compute slices.
            part = re.search(r"(?:^|[^0-9a-z])([1-7])g\.?\d+gb", model.lower())
            return round(whole * int(part.group(1)) / 7 if part else whole, 2)
    return None


def weight(model: str, overrides: dict[str, float]) -> float:
    """Rough training speed relative to an A100 40GB: the geometric mean of the
    compute and bandwidth ratios, since real jobs are bound by both."""
    if model.lower() in overrides:
        return overrides[model.lower()]
    rated = _rated(model)
    return UNKNOWN if rated is None else rated


def known(model: str, overrides: dict[str, float]) -> bool:
    return model.lower() in overrides or _rated(model) is not None


def sort_key(model: str, overrides: dict[str, float]) -> tuple:
    return (not known(model, overrides), -weight(model, overrides), model)


def beyond(model: str, below: str, above: str, overrides: dict[str, float]) -> bool:
    """Is this card slower than `below` or faster than `above`? Either may be
    empty. Unknown cards are never beyond, and any A100 is still an A100."""
    if not known(model, overrides):
        return False
    speed = weight(model, overrides)
    # a100_80gb and A100-SXM4 are an a100; an a100 is not an a10.
    spelled = "[^a-z0-9]*".join(re.sub(r"[^a-z0-9]", "", above.lower()))
    variant = re.search(spelled + r"(?!\d)", model.lower())
    return bool(below and speed < weight(below, overrides)
                or above and speed > weight(above, overrides) and not variant)
