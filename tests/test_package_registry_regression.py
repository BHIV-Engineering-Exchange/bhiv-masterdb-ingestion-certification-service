"""Regression tests for PackageRegistryService created_at preservation and retrieval ordering."""
from models import PackageStatus
from tests.test_dataset_retrieval_service import make_services, promote_to


def test_register_assigns_strictly_monotonic_created_at(tmp_path):
    registry, _, _, _ = make_services(tmp_path)
    p1 = registry.register("ds-mono", "1.0.0", "2", "AI", "text", "en", "kavy")
    p2 = registry.register("ds-mono", "2.0.0", "2", "AI", "text", "en", "kavy")
    p3 = registry.register("ds-mono", "3.0.0", "2", "AI", "text", "en", "kavy")
    assert p1.created_at < p2.created_at < p3.created_at


def test_promote_preserves_original_created_at(tmp_path):
    registry, _, _, _ = make_services(tmp_path)
    pkg = registry.register("ds-promote", "1.0.0", "2", "AI", "text", "en", "kavy")
    original_created_at = pkg.created_at

    promote_to(
        registry,
        pkg.package_id,
        PackageStatus.INGESTED,
        PackageStatus.VALIDATED,
        PackageStatus.VERIFIED,
        PackageStatus.CERTIFIED,
    )
    reloaded = registry.get(pkg.package_id)
    assert reloaded.created_at == original_created_at
    assert reloaded.status == PackageStatus.CERTIFIED


def test_deprecating_older_package_does_not_make_it_newest(tmp_path):
    registry, _, _, retrieval = make_services(tmp_path)
    pkg1 = registry.register("ds-dep-order", "1.0.0", "2", "AI", "text", "en", "kavy")
    pkg2 = registry.register("ds-dep-order", "2.0.0", "2", "AI", "text", "en", "kavy")
    pkg1_created = pkg1.created_at
    pkg2_created = pkg2.created_at
    assert pkg1_created < pkg2_created

    promote_to(
        registry,
        pkg1.package_id,
        PackageStatus.INGESTED,
        PackageStatus.VALIDATED,
        PackageStatus.VERIFIED,
        PackageStatus.CERTIFIED,
    )
    promote_to(
        registry,
        pkg2.package_id,
        PackageStatus.INGESTED,
        PackageStatus.VALIDATED,
        PackageStatus.VERIFIED,
        PackageStatus.CERTIFIED,
    )

    # Deprecate older pkg1 AFTER pkg2 was certified
    deprecated_pkg1 = registry.deprecate(pkg1.package_id, actor="kavy", reason="superseded by 2.0.0")
    assert deprecated_pkg1.created_at == pkg1_created
    assert deprecated_pkg1.created_at < pkg2_created

    # get_by_dataset_id and dataset_retrieval.reference must both still pick pkg2 (2.0.0)
    assert registry.get_by_dataset_id("ds-dep-order").package_id == pkg2.package_id
    ref = retrieval.reference("ds-dep-order")
    assert ref["package_id"] == pkg2.package_id
    assert ref["dataset_version"] == "2.0.0"

    # Even if both are deprecated, newest registered (pkg2) remains newest
    registry.deprecate(pkg2.package_id, actor="kavy", reason="deprecated too")
    assert registry.get_by_dataset_id("ds-dep-order").package_id == pkg2.package_id
    ref_all_dep = retrieval.reference("ds-dep-order")
    assert ref_all_dep["package_id"] == pkg2.package_id
    assert ref_all_dep["dataset_version"] == "2.0.0"
