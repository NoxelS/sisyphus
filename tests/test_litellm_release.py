import copy
import unittest

import yaml

from scripts import check_litellm_release


class LiteLLMReleaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.chart = yaml.safe_load(check_litellm_release.CHART.read_text())
        cls.release = yaml.safe_load(check_litellm_release.RELEASE.read_text())
        cls.kustomization = yaml.safe_load(
            check_litellm_release.KUSTOMIZATION.read_text()
        )

    def validate(
        self,
        release: dict,
        kustomization: dict | None = None,
        chart: dict | None = None,
    ) -> None:
        check_litellm_release.validate_documents(
            chart or self.chart,
            release,
            kustomization or self.kustomization,
        )

    def test_repository_release_is_safe(self) -> None:
        self.validate(self.release)

    def test_accepts_matching_release_versions(self) -> None:
        chart = copy.deepcopy(self.chart)
        chart["spec"]["ref"]["tag"] = "1.115.1"
        release = copy.deepcopy(self.release)
        release["spec"]["values"]["image"]["tag"] = (
            "v1.115.1@sha256:" + "a" * 64
        )

        self.validate(release, chart=chart)

    def test_accepts_newer_application_image_than_chart(self) -> None:
        chart = copy.deepcopy(self.chart)
        chart["spec"]["ref"]["tag"] = "1.110.4"
        release = copy.deepcopy(self.release)
        release["spec"]["values"]["image"]["tag"] = (
            "v1.115.1@sha256:" + "a" * 64
        )

        self.validate(release, chart=chart)

    def test_accepts_renovate_image_tag_without_v_prefix(self) -> None:
        release = copy.deepcopy(self.release)
        image = release["spec"]["values"]["image"]
        image["tag"] = image["tag"].removeprefix("v")

        self.validate(release)

    def test_rejects_image_without_digest(self) -> None:
        release = copy.deepcopy(self.release)
        release["spec"]["values"]["image"]["tag"] = "v1.115.1"

        with self.assertRaisesRegex(ValueError, "must pin a release version and"):
            self.validate(release)

    def test_rejects_chart_newer_than_application_image(self) -> None:
        chart = copy.deepcopy(self.chart)
        chart["spec"]["ref"]["tag"] = "1.116.0"
        release = copy.deepcopy(self.release)
        release["spec"]["values"]["image"]["tag"] = (
            "v1.115.1@sha256:" + "a" * 64
        )

        with self.assertRaisesRegex(ValueError, "newer than pinned image"):
            self.validate(release, chart=chart)

    def test_rejects_unversioned_chart_tag(self) -> None:
        chart = copy.deepcopy(self.chart)
        chart["spec"]["ref"]["tag"] = "latest"

        with self.assertRaisesRegex(ValueError, "chart.*must pin a release version"):
            self.validate(self.release, chart=chart)

    def test_rejects_upgrade_without_migration_headroom(self) -> None:
        release = copy.deepcopy(self.release)
        release["spec"]["values"]["resources"]["requests"]["memory"] = "4Gi"

        with self.assertRaisesRegex(ValueError, "single-node upgrade budget"):
            self.validate(release)

    def test_rejects_migration_request_that_cannot_bootstrap(self) -> None:
        release = copy.deepcopy(self.release)
        migration = release["spec"]["values"]["migrationJob"]
        migration["resources"]["requests"]["memory"] = "2Gi"

        with self.assertRaisesRegex(ValueError, "bootstrap headroom"):
            self.validate(release)

    def test_rejects_helm_timeout_shorter_than_migration(self) -> None:
        release = copy.deepcopy(self.release)
        release["spec"]["timeout"] = "15m"

        with self.assertRaisesRegex(ValueError, "migration deadline"):
            self.validate(release)

    def test_rejects_kustomization_timeout_without_margin(self) -> None:
        kustomization = copy.deepcopy(self.kustomization)
        kustomization["spec"]["timeout"] = "20m"

        with self.assertRaisesRegex(ValueError, "Kustomization timeout"):
            self.validate(self.release, kustomization)


class BitnamiImagePinTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.releases = [
            yaml.safe_load(path.read_text())
            for path in check_litellm_release.DEPENDENCY_RELEASES
        ]

    def test_repository_dependency_images_are_pinned(self) -> None:
        for release in self.releases:
            with self.subTest(release=release["metadata"]["name"]):
                check_litellm_release.validate_dependency_image(release)

    def test_renovate_tag_update_does_not_leave_an_active_override(self) -> None:
        for original in self.releases:
            release = copy.deepcopy(original)
            image = release["spec"]["values"]["image"]
            old_digest = image["tag"].split("@", 1)[1]
            image["tag"] = "latest@sha256:" + "a" * 64
            with self.subTest(release=release["metadata"]["name"]):
                check_litellm_release.validate_dependency_image(release)
                image["digest"] = old_digest
                with self.assertRaisesRegex(ValueError, "image.digest must be explicitly empty"):
                    check_litellm_release.validate_dependency_image(release)

    def test_rejects_unpinned_dependency_images(self) -> None:
        for original in self.releases:
            release = copy.deepcopy(original)
            release["spec"]["values"]["image"]["tag"] = "latest"
            with self.subTest(release=release["metadata"]["name"]):
                with self.assertRaisesRegex(ValueError, "immutable SHA-256 digest"):
                    check_litellm_release.validate_dependency_image(release)

    def test_requires_explicitly_disabling_chart_digest_defaults(self) -> None:
        for original in self.releases:
            release = copy.deepcopy(original)
            del release["spec"]["values"]["image"]["digest"]
            with self.subTest(release=release["metadata"]["name"]):
                with self.assertRaisesRegex(ValueError, "image.digest must be explicitly empty"):
                    check_litellm_release.validate_dependency_image(release)


if __name__ == "__main__":
    unittest.main()
