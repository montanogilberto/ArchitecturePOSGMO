from agents.reviewer.visual_standard import check_css, check_jsx
from mcp_server.server import get_ui_patterns, get_visual_standard


def _luminance(hex_color: str) -> float:
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_pattern_is_served_to_agents():
    assert "visual_standard_by_company" in {p["patternId"] for p in get_ui_patterns()}


def test_resolves_by_company_without_borrowing_a_brand():
    loans, laundry, unknown = (get_visual_standard(c) for c in (1008, 1, 999999))
    assert loans["approved"] and loans["cssVars"]["--ion-color-primary"] == "#047857"
    for other in (laundry, unknown):
        assert not other["approved"] and "primary" not in other["tokens"]
        assert other["tokens"]["buttonRadius"]


def test_company_tokens_are_known_and_readable():
    data = get_visual_standard()
    for company in data["companies"].values():
        assert set(company["tokens"]) <= set(data["tokenToCssVar"])
        for name, value in company["tokens"].items():
            if value.startswith("#"):
                assert 1.05 / (_luminance(value) + 0.05) >= data["principles"]["minContrast"], name


def test_jsx_violations_flagged():
    assert check_jsx('<IonButton onClick={() => go({a: 1})} shape="round">Pagar</IonButton>')
    assert check_jsx("<div style={{ flex: 1 }} />")
    assert check_jsx("{companyId === 1008 ? <A/> : <B/>}")


def test_css_literals_flagged():
    assert len(check_css(".a{border-radius: 12px; color:#047857; font-family: 'Georgia', serif;}")) == 3


def test_tokens_pass():
    assert check_jsx('<IonButton expand="block">Ver ofertas</IonButton>') == []
    assert check_jsx('<IonButton shape="round"><IonIcon slot="icon-only" icon={x}/></IonButton>') == []
    assert check_css(".a{border-radius: var(--app-radius-card, 16px); color: var(--ion-color-primary, #047857)}"
                     " #add{border-radius:50%} .b{font-family: ui-monospace, monospace; border-radius: 999px;"
                     " background:#fff}") == []
