#!/usr/bin/env bash
# Build the ScaleMAS agent image of one ProgramBench task on a Docker host:
#   docker/build_image.sh owner__repo.commit
# The official cleanroom image programbench/<task with __ -> _1776_>:task_cleanroom_v6 must be pulled first.
# The image moves the reference executable to /reference/executable (root-owned, execute-only), copies the task's
# documentation into /work as a fresh git repository owned by the agent user (UID 10001), and adds the submission
# packer (scalemas/pack_ws.py). It installs no compiler, agent CLI or network tool. Tag:
# scalemas-pb/<task, lowercase, __ -> _1776_>:agent, which is run.py's default --image.
set -euo pipefail
TASK=${1:?usage: docker/build_image.sh owner__repo.commit}
[[ $TASK =~ ^[A-Za-z0-9_-]+__[A-Za-z0-9_.-]+\.[A-Za-z0-9]+$ ]] || { echo "invalid task id: $TASK" >&2; exit 2; }
ROOT=$(cd -- "$(dirname -- "$0")/.." && pwd)
BASE="programbench/${TASK/__/_1776_}:task_cleanroom_v6"
TAG="scalemas-pb/${TASK,,}:agent"
TAG=${TAG/__/_1776_}
docker image inspect "$BASE" >/dev/null
BUILD_CONTEXT=$(mktemp -d)
trap 'rm -rf -- "$BUILD_CONTEXT"' EXIT
cp "$ROOT/scalemas/pack_ws.py" "$BUILD_CONTEXT/pack_ws.py"
docker build --network=none --build-arg "BASE=$BASE" -t "$TAG" \
  -f "$ROOT/docker/Dockerfile" "$BUILD_CONTEXT"
