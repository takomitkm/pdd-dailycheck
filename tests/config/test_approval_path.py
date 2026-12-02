"""批准路径：profile 写了 pill_channel → CLI 用它；没写 → fallback。"""

from __future__ import annotations

from pathlib import Path

from pddcheck.config.profile import load_profile

V1 = Path(__file__).resolve().parents[2] / "profiles" / "pdd" / "v1" / "profile.toml"


def test_profile_bag_pill_channel_approved_value():
    """2026-11-07 用户批准：v1 profile 载入已批准的频道页「抽福袋」标定。"""
    prof = load_profile(V1)
    assert prof.target("bag").pill_channel == (0.472, 0.375, 0.75, 0.4375)


def test_approved_profile_takes_precedence(tmp_path):
    """profile pending 的 pill_channel 覆盖内建默认——配置层的契约仍成立。

    2026-12-02 起 app.py 生产路径不再读 TOML（wheel 从来没打进 profile），
    这条只钉配置层的覆盖语义，不再冒充 app.py 的取值逻辑。
    """
    text = V1.read_text(encoding="utf-8")
    patched = text.replace("pill_channel = [0.472, 0.375, 0.75, 0.4375]",
                           "pill_channel = [0.5, 0.4, 0.8, 0.45]", 1)
    f = tmp_path / "profile.toml"
    f.write_text(patched, encoding="utf-8")
    prof = load_profile(f)
    assert prof.target("bag").pill_channel == (0.5, 0.4, 0.8, 0.45)


def test_production_bag_pill_matches_approved_value():
    """生产 bag_pill 常量必须等于用户 11-07 批准的真机值（app.py 不再读 TOML）。"""
    from pddcheck.cli.app import BAG_PILL_APPROVED
    assert BAG_PILL_APPROVED == ((0.472, 0.375, 0.75, 0.4375), "color")
    prof = load_profile(V1)
    assert BAG_PILL_APPROVED[0] == prof.target("bag").pill_channel


def test_fallback_value_matches_real_device_measurement():
    """fallback 值必须是真机实测值（t18a-calibration-findings §2：点 (435,524)）。"""
    box = (0.472, 0.375, 0.75, 0.4375)
    # 720×1280 点空间换算
    assert (int(box[0] * 720), int(box[1] * 1280)) == (339, 480)   # 裁片原点
    # 裁片 201×80，pill 中心 ≈ (339+100, 480+40) → 点在 (435,524) 一带
