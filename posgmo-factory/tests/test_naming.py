from naming import pluralize


def test_regular_words_take_s():
    assert pluralize("supplier") == "suppliers"
    assert pluralize("factoryArtifact") == "factoryArtifacts"
    assert pluralize("category") == "categorys"  # historical +s kept for -y


def test_sibilant_endings_take_es():
    assert pluralize("address") == "addresses"
    assert pluralize("box") == "boxes"
    assert pluralize("branch") == "branches"


def test_empty():
    assert pluralize("") == ""
