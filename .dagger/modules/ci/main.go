package ci

import (
	"context"

	"dagger.io/dagger/core"
)

// uv + python 3.14 in one image; replaces the setup-uv + 3.14 runner setup.
const uvImage = "ghcr.io/astral-sh/uv:python3.14-bookworm-slim"

// Full flavor (not the python flavor): only it carries GO_GOLANGCI_LINT for
// the dagger module's .go files alongside the python linters. Beta tag is
// required: PYTHON_TY ships only on upstream main, no release tag carries it
// yet. Diff mode (VALIDATE_ALL_CODEBASE=false) needs the .git directory, so
// it is NOT excluded from the source.
const megalinterImage = "ghcr.io/oxsecurity/megalinter:beta"

// Excludes apply to every function; megalinter-reports is output, not input.
// Dagger module sources stay in: MegaLinter validates main.go, dagger.toml,
// dagger-module.toml and dagger.lock — only generated code excludes.
var sourceExcludes = []string{
	".dagger/modules/ci/cmd/**",
	".dagger/modules/ci/internal/**",
	".dagger/modules/ci/dagger.gen.go",
	".dagger/modules/ci/.dagger-generated.json",
	"**/.venv",
	"**/__pycache__",
	"**/uv-cache",
	"megalinter-reports",
}

type Ci struct {
	// +private
	Source *core.Directory
}

func New(ws *core.Workspace) *Ci {
	return &Ci{
		Source: ws.Directory("/", core.WorkspaceDirectoryOpts{
			Exclude: sourceExcludes,
		}),
	}
}

// Run the pytest suite in a uv container (sync is --frozen: uv.lock is the
// source of truth; wheel downloads still need the network).
func (m *Ci) Test(ctx context.Context) (string, error) {
	return core.NewContainer().
		From(uvImage).
		WithDirectory("/src", m.Source).
		WithWorkdir("/src").
		WithExec([]string{"uv", "sync", "--dev", "--frozen"}).
		WithExec([]string{"uv", "run", "pytest"}).
		Stdout(ctx)
}

// Run MegaLinter (full flavor) on files changed vs defaultBranch.
//
// Config comes from .mega-linter.yml inside the workspace. The mounted .git
// lets MegaLinter compute the diff-to-default-branch file list itself.
func (m *Ci) Lint(
	ctx context.Context,
	// +default="main"
	defaultBranch string,
) (string, error) {
	return core.NewContainer(core.ContainerOpts{
		// megalinter:beta (full flavor) publishes amd64 only. CI runners
		// are amd64; local arm64 runs go through emulation.
		Platform: "linux/amd64",
	}).
		From(megalinterImage).
		WithDirectory("/github/workspace", m.Source).
		WithEnvVariable("GITHUB_WORKSPACE", "/github/workspace").
		WithEnvVariable("DEFAULT_WORKSPACE", "/github/workspace").
		// The go replacements below invalidate caches the image's go 1.26
		// wrote under the default GOCACHE/GOMODCACHE (/root/.cache/go-build,
		// /go/pkg/mod — its std-lib modindex panics the new go). Redirect
		// to fresh dirs so the replaced toolchain starts clean.
		WithEnvVariable("GOCACHE", "/tmp/dagger-gocache").
		WithEnvVariable("GOMODCACHE", "/tmp/dagger-gomodcache").
		WithEnvVariable("GOPATH", "/tmp/dagger-gopath").
		// golangci-lint hard-sets GOTOOLCHAIN=local in its child go
		// processes, and the image ships go 1.26 (GOROOT /usr/lib/go,
		// plus independent copies at /usr/bin), but dagger.io/dagger
		// needs go 1.27. Replace go everywhere with the toolchain
		// go.work pins, checksum-verified, before linting.
		WithExec([]string{
			"bash", "-c",
			"curl -fsSL https://go.dev/dl/go1.27.5.linux-amd64.tar.gz -o /tmp/go.tgz && " +
				"echo '174b28eaedab04ef98bf14ee72d24122d14f66fcde618c76028b61d9f88fff91  /tmp/go.tgz' | sha256sum -c - && " +
				"tar -xzf /tmp/go.tgz -C /tmp && " +
				"rm -rf /usr/lib/go && mv /tmp/go /usr/lib/go && " +
				"ln -sf /usr/lib/go/bin/go /usr/bin/go && " +
				"ln -sf /usr/lib/go/bin/gofmt /usr/bin/gofmt && " +
				"go version",
		}).
		// The image's system python precedes /venvs/ty/bin on PATH, so ty
		// resolves the interpreter without the project deps installed by
		// PYTHON_TY_PRE_COMMANDS. Point it at the linter venv explicitly.
		// Env overrides the yaml config, so native mode is unaffected.
		WithEnvVariable("PYTHON_TY_ARGUMENTS", "--python /venvs/ty/bin/python").
		WithEnvVariable("VALIDATE_ALL_CODEBASE", "false").
		WithEnvVariable("DEFAULT_BRANCH", defaultBranch).
		// Docker mode must go through the image entrypoint: the
		// `megalinter run` CLI subcommand is the NATIVE runner and
		// force-sets MEGALINTER_NATIVE=true. entrypoint.sh also sets the
		// git safe.directory the diff mode needs.
		WithExec([]string{"/entrypoint.sh"}).
		Stdout(ctx)
}
