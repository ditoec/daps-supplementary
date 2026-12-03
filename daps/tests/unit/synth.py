"""Synthetic placement inputs for unit tests. Every value here is made up for testing the code
paths; none is a measurement, an estimate or an expected result."""
from daps.model import Links, Profiles, Provider, State, VerificationConfig

# synthetic seconds per node class on two made-up device types
EXEC = {"fast": 1.0, "slow": 3.0}
HEAVY = {"KSamplerTrajectory", "KSampler", "ImageUpscaleWithModel"}
CLASSES = ["CLIPTextEncode", "CLIPTextEncodeSDXLRefiner", "EmptyLatentImage", "EmptySD3LatentImage", "EmptyImage",
           "KSamplerTrajectory", "KSampler", "VAEDecode", "SaveImage", "LoadImage", "Canny", "ControlNetApplyAdvanced",
           "LatentUpscaleBy", "ImageUpscaleWithModel", "ImageCompositeMasked"]
MODELS = {"sd_xl_base_1.0.safetensors": 7.0, "sd_xl_refiner_1.0.safetensors": 6.0, "sdxl_vae.safetensors": 0.5,
          "controlnet-canny-sdxl-1.0.fp16.safetensors": 2.5, "RealESRGAN_x4plus.pth": 0.1,
          "flux1-schnell.safetensors": 20.0, "t5xxl_fp16.safetensors": 9.0, "clip_l.safetensors": 0.3,
          "ae.safetensors": 0.3}


def profiles(devices=("fast", "slow")):
    nodes = {c: {d: {"exec_s": EXEC[d] * (10 if c in HEAVY else 1), "act_gb": 1.0} for d in devices} for c in CLASSES}
    models = {f: {"size_gb": gb, "load_s": {d: gb for d in devices}} for f, gb in MODELS.items()}
    # W4's input image has no size in the workflow: a synthetic 1024x1024 RGB float tensor
    img = 1024 * 1024 * 3 * 4
    return Profiles(nodes, models, {"W4/1.0": img, "W4/2.0": img})


def vcfg(devices=("fast", "slow"), **kw):
    base = dict(calibrated_pairs={(a, b) for a in devices for b in devices}, p=0.1, k=3, c0=1, T=30,
                rho=1.0, v0=0.0, settlement_fee=0.0, value_of_time=1.0, price_per_s=1.0)
    base.update(kw)
    return VerificationConfig(**base)


def pool(spec):
    """spec: list of (id, owner, device, cap_gb[, extra kwargs])"""
    out = []
    for s in spec:
        extra = s[4] if len(s) > 4 else {}
        out.append(Provider(s[0], s[1], s[2], s[3], **extra))
    return out


def state(link="local", providers=(), **vkw):
    return State(profiles(), Links(access={p.id: link for p in providers}), vcfg(**vkw))
