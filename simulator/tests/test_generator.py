from simulator.generator import DataGenerator

CFG = {
    "fields": [
        {"name": "temperature_c", "base": 20, "amplitude": 5, "period_s": 100, "decimals": 2},
        {"name": "rh_pct", "base": 50, "noise_sd": 1, "null_rate": 0.5},
    ],
    "constants": {"sensor_status": "OK"},
}


def test_onda_y_constantes() -> None:
    g = DataGenerator(CFG, seed=1)
    assert g.sample(0)["temperature_c"] == 20
    assert g.sample(25)["temperature_c"] == 25
    assert g.sample(75)["temperature_c"] == 15
    assert g.sample(0)["sensor_status"] == "OK"


def test_determinista_y_con_nulos() -> None:
    a = [DataGenerator(CFG, seed=7).sample(t) for t in range(1)]
    b = [DataGenerator(CFG, seed=7).sample(t) for t in range(1)]
    assert a == b
    g = DataGenerator(CFG, seed=3)
    values = [g.sample(t)["rh_pct"] for t in range(400)]
    nulls = sum(v is None for v in values)
    assert 120 < nulls < 280
    assert all(40 < v < 60 for v in values if v is not None)
