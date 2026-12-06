"""Package registries by ecosystem, for a project's sandbox egress.

A project names the ecosystems it installs from (``[sandbox] ecosystems = ["rust"]``); a card's
containers may then reach those registries over HTTPS through the egress proxy, and nothing else
(prat.sandbox.egress). An installation can turn this off (``sandbox_project_egress = "none"``)
and list hosts itself in ``sandbox_egress``. A host matches an entry equal to it or ending in "."
plus it.

Standard library only: projects.py imports this while validating project files.
"""

from __future__ import annotations

# Base images a project's sandbox Dockerfile may start from (prat.sandbox.images): official
# distribution and language images. An entry ending in "/*" allows a registry path.
DEFAULT_BASE_IMAGES: tuple[str, ...] = (
    # Distributions and build bases.
    "debian", "ubuntu", "alpine", "fedora", "rockylinux", "almalinux", "buildpack-deps",
    # Languages.
    "python", "node", "php", "composer", "ruby", "golang", "rust", "gcc", "eclipse-temurin",
    "amazoncorretto", "maven", "gradle", "clojure", "elixir", "erlang", "haskell", "perl",
    "swift", "dart", "julia", "r-base", "mono", "mcr.microsoft.com/dotnet/*",
)  # fmt: skip


ECOSYSTEMS: dict[str, tuple[str, ...]] = {
    "python": ("pypi.org", "files.pythonhosted.org"),
    "node": ("registry.npmjs.org", "registry.yarnpkg.com"),
    "php": ("packagist.org", "repo.packagist.org", "github.com", "codeload.github.com",
            "api.github.com", "objects.githubusercontent.com"),
    "ruby": ("rubygems.org", "index.rubygems.org"),
    "go": ("proxy.golang.org", "sum.golang.org"),
    "rust": ("crates.io", "index.crates.io", "static.crates.io"),
    "java-maven": ("repo.maven.apache.org", "repo1.maven.org"),
    "java-gradle": ("plugins.gradle.org", "services.gradle.org", "downloads.gradle.org",
                    "repo.maven.apache.org", "repo1.maven.org"),
    "dotnet": ("api.nuget.org", "globalcdn.nuget.org"),
    "elixir": ("hex.pm", "repo.hex.pm", "builds.hex.pm"),
    "dart": ("pub.dev", "storage.googleapis.com"),
    "haskell": ("hackage.haskell.org",),
    "perl": ("cpan.metacpan.org", "fastapi.metacpan.org"),
    "r": ("cloud.r-project.org",),
    "swift": ("github.com", "codeload.github.com"),
}  # fmt: skip


def hosts(names: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """The registry hosts of ``names``, without repeats, in a stable order."""
    seen: list[str] = []
    for name in names:
        for host in ECOSYSTEMS.get(name, ()):
            if host not in seen:
                seen.append(host)
    return tuple(seen)
