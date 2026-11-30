#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
entrypoint="$repo_root/docker/mounted-source/entrypoint.sh"
delivery_entrypoint="$repo_root/docker/java-refactor-delivery/entrypoint.sh"
dockerfile="$repo_root/docker/java-refactor-delivery/Dockerfile.mounted-source"
dockerignore="$repo_root/.dockerignore"
tmp="$(mktemp -d "${TMPDIR:-/tmp}/mounted-source-contract.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT

# The mounted-source image is built from the repository root. Keep local
# worktrees, credentials, generated artifacts, and machine-only configuration
# out of that context while retaining the public environment template.
required_docker_ignores=(
  '.trial-worktrees'
  '.idea-trial-worktrees'
  'images'
  'runs'
  'batch_runs'
  '.smell-artifacts'
  '.codex_tmp'
  'backups'
  '.zcode'
  '.env*'
  'runtime/python/smell_core/defaults/projects.java.local.yaml'
  'node_modules'
  '.opencode/node_modules'
)
for pattern in "${required_docker_ignores[@]}"; do
  grep -Fqx -- "$pattern" "$dockerignore" || {
    echo "Missing required Docker context exclusion: $pattern" >&2
    exit 1
  }
done
grep -Fqx -- '!.env.example' "$dockerignore" || {
  echo 'Docker context must retain .env.example' >&2
  exit 1
}
awk '
  $0 == ".env*" { exclude_line = NR }
  $0 == "!.env.example" { include_line = NR }
  END { exit !(exclude_line > 0 && include_line > exclude_line) }
' "$dockerignore" || {
  echo 'The .env.example exception must follow the .env.* exclusion' >&2
  exit 1
}

mkdir -p "$tmp/deps/node_modules" "$tmp/deps/opencode-node_modules"
root_hash="$(shasum -a 256 "$repo_root/package-lock.json" | awk '{print $1}')"
opencode_hash="$(shasum -a 256 "$repo_root/.opencode/package-lock.json" | awk '{print $1}')"

AGENT_SOURCE_REQUIRE_READONLY=0 \
MOUNTED_SOURCE_CONTRACT_CHECK_ONLY=1 \
OPENCODE_AGENT_SOURCE="$repo_root" \
OPENCODE_RUNTIME_DEPS="$tmp/deps" \
AGENT_ROOT_LOCK_SHA256="$root_hash" \
AGENT_OPENCODE_LOCK_SHA256="$opencode_hash" \
bash "$entrypoint" >"$tmp/pass.log"
grep -q 'Mounted source dependency contract passed' "$tmp/pass.log"

set +e
AGENT_SOURCE_REQUIRE_READONLY=0 \
MOUNTED_SOURCE_CONTRACT_CHECK_ONLY=1 \
OPENCODE_AGENT_SOURCE="$repo_root" \
OPENCODE_RUNTIME_DEPS="$tmp/deps" \
AGENT_ROOT_LOCK_SHA256="$(printf '0%.0s' {1..64})" \
AGENT_OPENCODE_LOCK_SHA256="$opencode_hash" \
bash "$entrypoint" >"$tmp/mismatch.stdout" 2>"$tmp/mismatch.stderr"
status=$?
set -e
[[ "$status" == "78" ]] || { echo "Expected dependency mismatch exit 78, got $status" >&2; exit 1; }
grep -q 'AGENT_DEPENDENCY_MISMATCH: package-lock.json' "$tmp/mismatch.stderr"

# Mounted-source images intentionally execute the delivery entrypoint from the
# current source tree.  Older certified Java environments may contain the
# canonical offline Maven settings without the two byte-identical installed
# copies required by the current strict delivery check.  The mounted-source
# adapter must materialize only those copies in the container write layer; the
# delivery entrypoint remains responsible for validating them and the offline
# repository contract.
grep -Fq 'prepare_mounted_source_maven_settings()' "$delivery_entrypoint" || {
  echo 'Delivery entrypoint must prepare mounted-source Maven settings compatibility copies' >&2
  exit 1
}
grep -Fq 'MOUNTED_SOURCE_PREPARE_MAVEN_SETTINGS_ONLY' "$delivery_entrypoint" || {
  echo 'Mounted-source Maven settings preparation must be independently testable' >&2
  exit 1
}

maven_root="$tmp/maven-buildenv"
mkdir -p "$maven_root/offline-home/.m2/repository"
printf '%s\n' '<settings><mirrors/></settings>' >"$maven_root/maven-offline-settings.xml"
printf '%s\n' '<settings>stale-global</settings>' >"$maven_root/maven-global-settings.xml"
printf '%s\n' '<settings>stale-user</settings>' >"$maven_root/offline-home/.m2/settings.xml"

MOUNTED_SOURCE_PREPARE_MAVEN_SETTINGS_ONLY=1 \
OPENCODE_AGENT_SOURCE="$repo_root" \
MAVEN_OFFLINE_SETTINGS="$maven_root/maven-offline-settings.xml" \
MAVEN_GLOBAL_SETTINGS="$maven_root/maven-global-settings.xml" \
MAVEN_USER_SETTINGS="$maven_root/offline-home/.m2/settings.xml" \
MAVEN_OFFLINE_REPOSITORY="$maven_root/offline-home/.m2/repository" \
bash "$delivery_entrypoint" >"$tmp/maven-prepare.log"
grep -q 'Mounted source Maven settings prepared' "$tmp/maven-prepare.log"
cmp -s "$maven_root/maven-offline-settings.xml" "$maven_root/maven-global-settings.xml"
cmp -s "$maven_root/maven-offline-settings.xml" "$maven_root/offline-home/.m2/settings.xml"

# The ordinary delivery path keeps the strict immutable-image contract; only
# an active mounted-source contract may materialize compatibility copies.
printf '%s\n' '<settings>ordinary-delivery-drift</settings>' >"$maven_root/maven-global-settings.xml"
OPENCODE_AGENT_SOURCE= \
MOUNTED_SOURCE_PREPARE_MAVEN_SETTINGS_ONLY=1 \
MAVEN_OFFLINE_SETTINGS="$maven_root/maven-offline-settings.xml" \
MAVEN_GLOBAL_SETTINGS="$maven_root/maven-global-settings.xml" \
MAVEN_USER_SETTINGS="$maven_root/offline-home/.m2/settings.xml" \
MAVEN_OFFLINE_REPOSITORY="$maven_root/offline-home/.m2/repository" \
bash "$delivery_entrypoint" >"$tmp/maven-ordinary.log"
if cmp -s "$maven_root/maven-offline-settings.xml" "$maven_root/maven-global-settings.xml"; then
  echo 'Ordinary delivery must not repair Maven settings at runtime' >&2
  exit 1
fi

rm -f "$maven_root/maven-offline-settings.xml"
set +e
MOUNTED_SOURCE_PREPARE_MAVEN_SETTINGS_ONLY=1 \
OPENCODE_AGENT_SOURCE="$repo_root" \
MAVEN_OFFLINE_SETTINGS="$maven_root/maven-offline-settings.xml" \
MAVEN_GLOBAL_SETTINGS="$maven_root/maven-global-settings.xml" \
MAVEN_USER_SETTINGS="$maven_root/offline-home/.m2/settings.xml" \
MAVEN_OFFLINE_REPOSITORY="$maven_root/offline-home/.m2/repository" \
bash "$delivery_entrypoint" >"$tmp/maven-missing.stdout" 2>"$tmp/maven-missing.stderr"
status=$?
set -e
[[ "$status" == "70" ]] || { echo "Expected incomplete Maven environment exit 70, got $status" >&2; exit 1; }
grep -q 'Maven offline settings are incomplete' "$tmp/maven-missing.stderr"

# The public README invokes the delivery image's self-check before any sample
# manifest has selected a project JDK.  That branch must therefore install one
# deterministic image-owned Java toolchain into the self-check process rather
# than inheriting the base image PATH (which contains no javac).
self_check_jdk="$tmp/self-check-jdk"
fake_bin="$tmp/fake-bin"
mkdir -p "$self_check_jdk/bin" "$fake_bin"
for tool in java javac; do
  printf '%s\n' '#!/usr/bin/env bash' 'exit 0' >"$self_check_jdk/bin/$tool"
  chmod +x "$self_check_jdk/bin/$tool"
done
cat >"$fake_bin/node" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
if [[ "$JAVA_HOME" != "$EXPECTED_SELF_CHECK_JAVA_HOME" ]]; then
  echo 'self-check did not select the fixed Java home' >&2
  exit 1
fi
case "$PATH" in
  "$JAVA_HOME/bin:"*) ;;
  *) echo 'self-check did not prepend the fixed Java bin directory' >&2; exit 1 ;;
esac
if [[ ! -x "$JAVA_HOME/bin/java" || ! -x "$JAVA_HOME/bin/javac" ]]; then
  echo 'self-check Java toolchain is incomplete' >&2
  exit 1
fi
printf '%s\n' 'Self-check Java toolchain prepared'
EOF
chmod +x "$fake_bin/node"
cat >"$fake_bin/hostname" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' 'self-check-host'
EOF
cat >"$fake_bin/getent" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
chmod +x "$fake_bin/hostname" "$fake_bin/getent"

JAVA_HOME= \
PATH="$fake_bin:/usr/local/bin:/usr/bin:/bin" \
SELF_CHECK_JAVA_HOME="$self_check_jdk" \
EXPECTED_SELF_CHECK_JAVA_HOME="$self_check_jdk" \
OPENCODE_AGENT_SOURCE= \
MAVEN_OFFLINE_SETTINGS="$tmp/absent-maven-settings.xml" \
MAVEN_OFFLINE_REPOSITORY="$tmp/absent-maven-repository" \
bash "$delivery_entrypoint" self-check >"$tmp/self-check-java.log"
grep -q 'Self-check Java toolchain prepared' "$tmp/self-check-java.log"

# Non-Java images share this entrypoint for source mounting, but use their own
# language toolchains. Their self-check must not require the Java delivery JDK.
cat >"$fake_bin/node" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
if [[ "$JAVA_HOME" != "/opt/gumtree-jre" ]]; then
  echo 'non-Java self-check changed JAVA_HOME' >&2
  exit 1
fi
printf '%s\n' 'Non-Java self-check preserved its toolchain'
EOF
chmod +x "$fake_bin/node"

JAVA_HOME=/opt/gumtree-jre \
PATH="$fake_bin:/usr/local/bin:/usr/bin:/bin" \
SELF_CHECK_JAVA_HOME="$tmp/absent-java-jdk" \
DATASET_ROOT=/opt/dataset/smells/python \
OPENCODE_AGENT_SOURCE= \
MAVEN_OFFLINE_SETTINGS="$tmp/absent-maven-settings.xml" \
MAVEN_OFFLINE_REPOSITORY="$tmp/absent-maven-repository" \
bash "$delivery_entrypoint" self-check >"$tmp/self-check-nonjava.log"
grep -q 'Non-Java self-check preserved its toolchain' "$tmp/self-check-nonjava.log"

grep -q '^FROM ${DEPENDENCY_SOURCE_IMAGE} AS dependency_source$' "$dockerfile"
grep -q '^FROM ${DEPENDENCY_CLOSURE_IMAGE} AS dependency_closure$' "$dockerfile"
grep -q '^FROM ${BASE_ENV_IMAGE}$' "$dockerfile"
grep -q '^ARG BASE_ENV_IMAGE=opencode-smell-opencode:0.1.0-amd64$' "$dockerfile"
grep -q '^ARG DEPENDENCY_SOURCE_IMAGE=opencode-java-refactor-source:0.1.3-project-full-fixtures-v3$' "$dockerfile"
grep -q '^ARG DEPENDENCY_CLOSURE_IMAGE=opencode-java-refactor-dependency-source:0.1.3-project-full-closure-v3$' "$dockerfile"
grep -q '^ARG DELIVERY_IMAGE_TAG=opencode-java-refactor-env:latest$' "$dockerfile"
grep -q 'COPY docker/mounted-source/entrypoint.sh /usr/local/bin/run-mounted-opencode-agent' "$dockerfile"
grep -Fq 'required_files=(' "$entrypoint"
grep -Fq '  .dockerignore' "$entrypoint"
grep -Fq 'for path in package.json package-lock.json opencode.json .dockerignore; do' "$entrypoint"
grep -q 'org.opencontainers.refactor.agent-source-mode="mounted-readonly"' "$dockerfile"
grep -q 'org.opencontainers.refactor.idea-support="absent"' "$dockerfile"
grep -q '^ARG DATASET_SNAPSHOT=java-finding-contract-v6-20260828$' "$dockerfile"
grep -q '^ARG JAVA_DATASET_MANIFEST_SHA256=[0-9a-f]\{64\}$' "$dockerfile"
grep -q 'org.opencontainers.refactor.java-dataset-manifest-sha256=' "$dockerfile"
grep -q 'LC_ALL=C sha256sum -- \*.csv' "$dockerfile"
if grep -q 'REFUSED_BEQUEST_CSV_SHA256\|refused-bequest-csv-sha256' "$dockerfile"; then
  echo "Mounted dataset lock must cover all Java smell CSVs" >&2
  exit 1
fi
grep -q 'SMELL_PROJECTS=/opt/opencode-runtime/projects.docker.yaml' "$dockerfile"
grep -Fq 'COPY docker/java-refactor-delivery/projects.java.docker.yaml \' "$dockerfile"
if grep -Fq 'runtime/python/smell_core/defaults/projects.java.docker.yaml' "$dockerfile"; then
  echo "Mounted image must copy the canonical project_full manifest from its build asset" >&2
  exit 1
fi
grep -q 'COPY --from=dependency_source /etc/gitconfig /etc/gitconfig' "$dockerfile"
grep -q 'COPY --from=dependency_closure /opt/buildenv/ /opt/buildenv/' "$dockerfile"
grep -q 'COPY --from=dependency_source /opt/projects/ /opt/projects/' "$dockerfile"
grep -q 'test ! -e /opt/opencode-refactor' "$dockerfile"
grep -q 'test ! -e /opt/idea' "$dockerfile"
grep -q 'test ! -e /opt/idea-refactoring' "$dockerfile"
if grep -E '^COPY (\.opencode|runtime/python|scripts|docker/java-refactor-delivery/entrypoint\.sh)' "$dockerfile" | grep -Fv 'COPY scripts/update_project_revision_metadata.py /tmp/update_project_revision_metadata.py'; then
  echo "Environment image must not copy Agent source" >&2
  exit 1
fi
if grep -Fqx 'ENTRYPOINT ["/usr/local/bin/run-java-refactor-delivery"]' "$dockerfile"; then
  echo "Environment image must enter through the mounted-source contract" >&2
  exit 1
fi

# benchmark-worker owns a separate results root. Its verifier artifacts must be
# derived from that root instead of silently falling back to the image's /runs.
grep -Fq 'benchmark_artifact_root="$benchmark_results_root/artifacts"' "$delivery_entrypoint"
grep -Fq 'Cannot create benchmark artifact directory: $benchmark_artifact_root' "$delivery_entrypoint"
grep -Fq 'Cannot assign benchmark results to $RUN_AS_USER: $benchmark_results_root' "$delivery_entrypoint"
grep -Fq 'runuser -u "$RUN_AS_USER" -- test -w "$benchmark_artifact_root"' "$delivery_entrypoint"
grep -Fq 'prepare_compiler_cache_for_run_user()' "$delivery_entrypoint"
grep -Fq 'CCACHE_DIR must use /var/cache/refactoragent/ccache' "$delivery_entrypoint"
grep -Fq 'chown "$RUN_AS_USER:$RUN_AS_USER" "$cache_dir"' "$delivery_entrypoint"
if grep -Fq 'chown -R "$RUN_AS_USER:$RUN_AS_USER" "$cache_dir"' "$delivery_entrypoint"; then
  echo "Compiler cache initialization must not recursively chown persistent entries" >&2
  exit 1
fi
grep -Fq 'runuser -u "$RUN_AS_USER" -- test -w "$cache_dir"' "$delivery_entrypoint"
grep -Fq 'export CCACHE_UMASK=000' "$delivery_entrypoint"
test "$(grep -Fc 'prepare_compiler_cache_for_run_user' "$delivery_entrypoint")" -ge 3
grep -Fq 'benchmark_worker_env+=("CCACHE_DIR=$benchmark_ccache_dir")' "$delivery_entrypoint"
grep -Fq '/tmp/idea-cache /tmp/idea-state /tmp/idea-runtime' "$delivery_entrypoint"
grep -Fq 'env "${benchmark_worker_env[@]}"' "$delivery_entrypoint"
echo "Mounted source contract self-check passed"
