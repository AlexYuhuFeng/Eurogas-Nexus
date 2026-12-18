"""The numerical-bundle fingerprint covers the engines that moved to Eurogas Quant (issue #236)."""

from importlib import resources

from eurogas_nexus.application import calculation_manifest


def test_fingerprint_covers_the_eurogas_quant_engine_source(monkeypatch) -> None:
    calculation_manifest.numerical_bundle_fingerprint.cache_clear()
    before = calculation_manifest.numerical_bundle_fingerprint()

    real_files = resources.files
    target = real_files("eurogas_quant").joinpath("optimization", "whole_book.py")
    original = target.read_bytes

    class _Changed:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def iterdir(self):
            for item in self._inner.iterdir():
                yield _Changed(item)

        def read_bytes(self):
            data = self._inner.read_bytes()
            return data + b"# changed" if str(self._inner) == str(target) else data

    def files(package):
        found = real_files(package)
        return _Changed(found) if package == "eurogas_quant" else found

    monkeypatch.setattr(calculation_manifest.resources, "files", files)
    calculation_manifest.numerical_bundle_fingerprint.cache_clear()
    try:
        assert original() is not None
        assert calculation_manifest.numerical_bundle_fingerprint() != before, (
            "A change to Eurogas Quant engine source must change the numerical-bundle fingerprint"
        )
    finally:
        calculation_manifest.numerical_bundle_fingerprint.cache_clear()
