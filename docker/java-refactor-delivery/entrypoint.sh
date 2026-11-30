#!/usr/bin/env bash
set -euo pipefail

DATASET_ROOT="${DATASET_ROOT:-/opt/dataset/java/delivery_schema}"
RUNS_ROOT="${RUNS_ROOT:-/runs}"
RUN_AS_USER="${RUN_AS_USER:-smell}"
MODEL_EGRESS_ONLY="${MODEL_EGRESS_ONLY:-1}"
MAVEN_OFFLINE_REPOSITORY="${MAVEN_OFFLINE_REPOSITORY:-/opt/buildenv/offline-home/.m2/repository}"
MAVEN_OFFLINE_REPOSITORY_ID="${MAVEN_OFFLINE_REPOSITORY_ID:-local-all}"
MAVEN_OFFLINE_SETTINGS="${MAVEN_OFFLINE_SETTINGS:-/opt/buildenv/maven-offline-settings.xml}"
MAVEN_GLOBAL_SETTINGS="${MAVEN_GLOBAL_SETTINGS:-/opt/buildenv/maven-global-settings.xml}"
MAVEN_USER_SETTINGS="${MAVEN_USER_SETTINGS:-/opt/buildenv/offline-home/.m2/settings.xml}"

check_maven_offline_settings() {
  local candidate
  for candidate in "$MAVEN_GLOBAL_SETTINGS" "$MAVEN_USER_SETTINGS"; do
    if [[ ! -f "$candidate" ]] || ! cmp -s "$MAVEN_OFFLINE_SETTINGS" "$candidate"; then
      echo "Maven settings are not pinned to the bundled offline mirror: $candidate" >&2
      return 1
    fi
  done
}

check_maven_offline_repository() {
  python3 /opt/opencode-refactor/scripts/normalize_maven_offline_repo.py \
    --check \
    --repository "$MAVEN_OFFLINE_REPOSITORY" \
    --repository-id "$MAVEN_OFFLINE_REPOSITORY_ID"
}

prepare_mounted_source_maven_settings() {
  # The mounted-source image executes this entrypoint from the current source
  # tree, so its source contract may be newer than the immutable environment
  # layer.  The canonical offline settings remain environment-owned; only
  # materialize their two required copies in this container's write layer.
  [[ -n "${OPENCODE_AGENT_SOURCE:-}" ]] || return 0
  [[ -d "$OPENCODE_AGENT_SOURCE" ]] || {
    echo "Mounted agent source directory not found: $OPENCODE_AGENT_SOURCE" >&2
    return 66
  }
  if [[ ! -e "$MAVEN_OFFLINE_SETTINGS" && ! -e "$MAVEN_OFFLINE_REPOSITORY" ]]; then
    return 0
  fi
  [[ -f "$MAVEN_OFFLINE_SETTINGS" ]] || {
    echo "Maven offline settings are incomplete: $MAVEN_OFFLINE_SETTINGS" >&2
    return 70
  }
  [[ -d "$MAVEN_OFFLINE_REPOSITORY" ]] || {
    echo "Maven offline repository is incomplete: $MAVEN_OFFLINE_REPOSITORY" >&2
    return 70
  }

  mkdir -p "$(dirname "$MAVEN_GLOBAL_SETTINGS")" "$(dirname "$MAVEN_USER_SETTINGS")" || {
    echo "Cannot prepare Maven settings directories" >&2
    return 70
  }
  if [[ ! -f "$MAVEN_GLOBAL_SETTINGS" ]] \
      || ! cmp -s "$MAVEN_OFFLINE_SETTINGS" "$MAVEN_GLOBAL_SETTINGS"; then
    install -m 0644 "$MAVEN_OFFLINE_SETTINGS" "$MAVEN_GLOBAL_SETTINGS" || {
      echo "Cannot prepare Maven global settings: $MAVEN_GLOBAL_SETTINGS" >&2
      return 70
    }
  fi
  if [[ ! -f "$MAVEN_USER_SETTINGS" ]] \
      || ! cmp -s "$MAVEN_OFFLINE_SETTINGS" "$MAVEN_USER_SETTINGS"; then
    install -m 0644 "$MAVEN_OFFLINE_SETTINGS" "$MAVEN_USER_SETTINGS" || {
      echo "Cannot prepare Maven user settings: $MAVEN_USER_SETTINGS" >&2
      return 70
    }
  fi
}

ensure_local_hostname() {
  local current_hostname
  current_hostname="$(hostname)"
  if getent hosts "$current_hostname" >/dev/null 2>&1; then
    return 0
  fi
  if [[ "$(id -u)" != "0" ]]; then
    echo "Container hostname is not locally resolvable: $current_hostname" >&2
    return 69
  fi
  printf '127.0.0.1\t%s\n' "$current_hostname" >> /etc/hosts
  getent hosts "$current_hostname" >/dev/null 2>&1
}

prepare_mounted_source_maven_settings

# The prepared AutoRefactor image ships a clock policy for its frozen Stirling fixtures.
if [[ -f /opt/benchmark-test-runtime/stirling-test-clock.gradle ]]; then
  install -D -m 0644 /opt/opencode-refactor/runtime/gradle/stirling-certificate-clock.gradle \
    /opt/buildenv/offline-home/.gradle/init.d/stirling-certificate-clock.gradle
fi
if [[ "${MOUNTED_SOURCE_PREPARE_MAVEN_SETTINGS_ONLY:-0}" == "1" ]]; then
  echo "Mounted source Maven settings prepared"
  exit 0
fi

ensure_local_hostname
if [[ -e "$MAVEN_OFFLINE_SETTINGS" || -e "$MAVEN_OFFLINE_REPOSITORY" ]]; then
  [[ -f "$MAVEN_OFFLINE_SETTINGS" ]] || {
    echo "Maven offline settings are incomplete: $MAVEN_OFFLINE_SETTINGS" >&2
    exit 70
  }
  [[ -d "$MAVEN_OFFLINE_REPOSITORY" ]] || {
    echo "Maven offline repository is incomplete: $MAVEN_OFFLINE_REPOSITORY" >&2
    exit 70
  }
  check_maven_offline_settings
  check_maven_offline_repository
fi

prepare_opencode_auth_json_for_run_user() {
  local source="${OPENCODE_AUTH_JSON:-}"
  if [[ -z "$source" ]]; then
    source="/opt/buildenv/offline-home/.local/share/opencode/auth.json"
  fi
  if [[ ! -f "$source" ]]; then
    return 0
  fi
  if [[ "$(id -u)" == "0" && "$RUN_AS_USER" != "root" ]]; then
    local target_dir="/tmp/opencode-auth/$RUN_AS_USER"
    local target="$target_dir/auth.json"
    install -d -m 700 -o "$RUN_AS_USER" -g "$RUN_AS_USER" "$target_dir"
    cp "$source" "$target"
    chown "$RUN_AS_USER:$RUN_AS_USER" "$target"
    chmod 600 "$target"
    export OPENCODE_AUTH_JSON="$target"
    return 0
  fi
  export OPENCODE_AUTH_JSON="$source"
}

prepare_build_cache_directory() {
  local cache_dir="$1"
  if [[ "$(id -u)" == "0" && "$RUN_AS_USER" != "root" ]]; then
    if ! mkdir -p "$cache_dir"; then
      echo "Compiler cache directory cannot be created: $cache_dir" >&2
      exit 73
    fi
    if ! runuser -u "$RUN_AS_USER" -- test -w "$cache_dir" \
      && ! chown "$RUN_AS_USER:$RUN_AS_USER" "$cache_dir"; then
      echo "Compiler cache directory ownership cannot be initialized: $cache_dir" >&2
      exit 73
    fi
    if ! runuser -u "$RUN_AS_USER" -- test -w "$cache_dir"; then
      echo "Compiler cache directory is not writable by $RUN_AS_USER: $cache_dir" >&2
      exit 73
    fi
  elif ! mkdir -p "$cache_dir" || [[ ! -w "$cache_dir" ]]; then
    echo "Compiler cache directory is not writable: $cache_dir" >&2
    exit 73
  fi
}

prepare_gradle_cache_for_run_user() {
  local cache_dir="${SMELL_GRADLE_CACHE_DIR:-}"
  [[ -n "$cache_dir" ]] || return 0
  if [[ "$cache_dir" != "/var/cache/refactoragent/gradle-build" ]]; then
    echo "SMELL_GRADLE_CACHE_DIR must use /var/cache/refactoragent/gradle-build" >&2
    exit 64
  fi
  prepare_build_cache_directory "$cache_dir"
  export SMELL_GRADLE_CACHE_ARGS="--build-cache --init-script=/opt/opencode-refactor/runtime/gradle/compile-cache.gradle"
}

prepare_compiler_cache_for_run_user() {
  local cache_dir="${CCACHE_DIR:-}"
  [[ -n "$cache_dir" ]] || return 0
  if [[ "$cache_dir" != "/var/cache/refactoragent/ccache" ]]; then
    echo "CCACHE_DIR must use /var/cache/refactoragent/ccache" >&2
    exit 64
  fi
  prepare_build_cache_directory "$cache_dir"
  export CCACHE_UMASK=000
}

prepare_self_check_java_toolchain() {
  local java_home="${SELF_CHECK_JAVA_HOME:-/opt/buildenv/jdks/temurin-17}"
  if [[ ! -x "$java_home/bin/java" || ! -x "$java_home/bin/javac" ]]; then
    echo "Self-check Java toolchain is incomplete: $java_home" >&2
    exit 70
  fi
  export JAVA_HOME="$java_home"
  export PATH="$JAVA_HOME/bin:$PATH"
}

if [[ "${1:-}" == "bash" || "${1:-}" == "sh" ]]; then
  exec "$@"
fi

if [[ "${1:-}" == "self-check" || "${1:-}" == "smell-verify-self-check" ]]; then
  if [[ "$DATASET_ROOT" == */java/delivery_schema ]]; then
    prepare_self_check_java_toolchain
  fi
  shift
  exec node /opt/opencode-refactor/scripts/self_check_smell_verify.mjs --require-dataset "$@"
fi

if [[ "${1:-}" == "baseline-check" ]]; then
  shift
  mkdir -p "$RUNS_ROOT"
  if [[ "$(id -u)" == "0" && "$RUN_AS_USER" != "root" ]]; then
    chown -R "$RUN_AS_USER:$RUN_AS_USER" "$RUNS_ROOT"
    exec runuser -u "$RUN_AS_USER" -- python3 /opt/opencode-refactor/scripts/self_check_java_baselines.py \
      --report "$RUNS_ROOT/baseline-preflight.json" \
      "$@"
  fi
  exec python3 /opt/opencode-refactor/scripts/self_check_java_baselines.py \
    --report "$RUNS_ROOT/baseline-preflight.json" \
    "$@"
fi

if [[ "${1:-}" == "dependency-audit" ]]; then
  shift
  mkdir -p "$RUNS_ROOT"
  if [[ "$(id -u)" == "0" && "$RUN_AS_USER" != "root" ]]; then
    chown -R "$RUN_AS_USER:$RUN_AS_USER" "$RUNS_ROOT"
    exec runuser -u "$RUN_AS_USER" -- \
      python3 /opt/opencode-refactor/scripts/audit_java_image_dependencies.py "$@"
  fi
  exec python3 /opt/opencode-refactor/scripts/audit_java_image_dependencies.py "$@"
fi

if [[ "$MODEL_EGRESS_ONLY" != "1" ]]; then
  echo "MODEL_EGRESS_ONLY must remain enabled for this delivery image." >&2
  exit 64
fi

if [[ ! -d "$DATASET_ROOT" ]]; then
  echo "Dataset directory not found: $DATASET_ROOT" >&2
  exit 66
fi

if [[ "${1:-}" == "benchmark-worker" ]]; then
  shift
  if [[ "$(id -u)" != "0" ]]; then
    echo "benchmark-worker must start as root so the delivery entrypoint can prepare permissions and drop privileges." >&2
    exit 77
  fi
  if [[ "$RUN_AS_USER" == "root" ]] || ! id "$RUN_AS_USER" >/dev/null 2>&1; then
    echo "benchmark-worker requires a valid non-root RUN_AS_USER; got: $RUN_AS_USER" >&2
    exit 64
  fi

  benchmark_runner="${BENCHMARK_WORKER_SCRIPT:-/control/run_worker.py}"
  benchmark_results_root=""
  benchmark_secret_source=""
  benchmark_args=()
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --results-root)
        [[ $# -ge 2 ]] || { echo "--results-root requires a value" >&2; exit 64; }
        benchmark_results_root="$2"
        benchmark_args+=("$1" "$2")
        shift 2
        ;;
      --secret-file)
        [[ $# -ge 2 ]] || { echo "--secret-file requires a value" >&2; exit 64; }
        benchmark_secret_source="$2"
        shift 2
        ;;
      *)
        benchmark_args+=("$1")
        shift
        ;;
    esac
  done

  [[ -f "$benchmark_runner" ]] || { echo "Benchmark worker not found: $benchmark_runner" >&2; exit 66; }
  [[ -n "$benchmark_results_root" ]] || { echo "benchmark-worker requires --results-root" >&2; exit 64; }
  [[ -s "$benchmark_secret_source" ]] || { echo "Benchmark secret file is missing or empty" >&2; exit 66; }
  benchmark_artifact_root="$benchmark_results_root/artifacts"
  benchmark_ccache_dir="${CCACHE_DIR:-}"

  benchmark_secret_target="/dev/shm/minimax-api-key.$$.secret"
  install -m 400 -o "$RUN_AS_USER" -g "$RUN_AS_USER" \
    "$benchmark_secret_source" "$benchmark_secret_target"
  benchmark_args+=("--secret-file" "$benchmark_secret_target")

  mkdir -p /tmp/opencode-refactor-worktrees \
    /tmp/idea-system /tmp/idea-config /tmp/idea-log /tmp/idea-data \
    /tmp/idea-cache /tmp/idea-state /tmp/idea-runtime
  if ! mkdir -p "$benchmark_results_root" "$benchmark_artifact_root"; then
    echo "Cannot create benchmark artifact directory: $benchmark_artifact_root" >&2
    exit 73
  fi
  if ! chown -R "$RUN_AS_USER:$RUN_AS_USER" "$benchmark_results_root"; then
    echo "Cannot assign benchmark results to $RUN_AS_USER: $benchmark_results_root" >&2
    exit 73
  fi
  chown -R "$RUN_AS_USER:$RUN_AS_USER" \
    /tmp/opencode-refactor-worktrees \
    /tmp/idea-system /tmp/idea-config /tmp/idea-log /tmp/idea-data \
    /tmp/idea-cache /tmp/idea-state /tmp/idea-runtime
  if ! runuser -u "$RUN_AS_USER" -- test -w "$benchmark_artifact_root"; then
    echo "Benchmark artifact directory is not writable by $RUN_AS_USER: $benchmark_artifact_root" >&2
    exit 73
  fi

  benchmark_worker_env=("SMELL_ARTIFACT_ROOT=$benchmark_artifact_root")
  if [[ -n "$benchmark_ccache_dir" ]]; then
    prepare_compiler_cache_for_run_user
    benchmark_worker_env+=("CCACHE_DIR=$benchmark_ccache_dir")
    benchmark_worker_env+=("CCACHE_UMASK=$CCACHE_UMASK")
  fi

  exec runuser -u "$RUN_AS_USER" -- \
    env "${benchmark_worker_env[@]}" \
    python3 "$benchmark_runner" "${benchmark_args[@]}"
fi

mkdir -p "$RUNS_ROOT" \
  /tmp/idea-system /tmp/idea-config /tmp/idea-log /tmp/idea-data \
  /tmp/idea-cache /tmp/idea-state /tmp/idea-runtime
if [[ "$(id -u)" == "0" && "$RUN_AS_USER" != "root" ]]; then
  chown -R "$RUN_AS_USER:$RUN_AS_USER" \
    "$RUNS_ROOT" \
    /tmp/idea-system /tmp/idea-config /tmp/idea-log /tmp/idea-data \
    /tmp/idea-cache /tmp/idea-state /tmp/idea-runtime
elif [[ ! -w "$RUNS_ROOT" ]]; then
  echo "Runs directory is not writable: $RUNS_ROOT" >&2
  exit 73
fi

prepare_compiler_cache_for_run_user
prepare_gradle_cache_for_run_user
prepare_opencode_auth_json_for_run_user

if [[ $# -gt 0 ]]; then
  if [[ "$(id -u)" == "0" && "$RUN_AS_USER" != "root" ]]; then
    exec runuser -u "$RUN_AS_USER" -- python3 /opt/opencode-refactor/scripts/run_smell_dataset.py \
      --runs-root "$RUNS_ROOT" \
      "$@"
  fi
  exec python3 /opt/opencode-refactor/scripts/run_smell_dataset.py \
    --runs-root "$RUNS_ROOT" \
    "$@"
fi

echo "Usage: run-java-refactor-delivery --dataset /opt/dataset/java/delivery_schema/<smell>.csv --model <provider/model> [filters]" >&2
echo "       run-java-refactor-delivery benchmark-worker --plan <plan.json> --results-root <dir> --secret-file <file>" >&2
echo "Available datasets:" >&2
find "$DATASET_ROOT" -maxdepth 1 -name '*.csv' -print | sort >&2
exit 64
