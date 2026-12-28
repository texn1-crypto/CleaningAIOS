# Dependency security baseline

CI runs `pip-audit` against the pinned Python requirements and blocks every
new known vulnerability. Direct dependencies and compatible transitive packages
must be upgraded before merge whenever a fixed release exists.

The Python audit and the production image scan are separate blocking checks.
An audit failure keeps the overall CI workflow red even when functional tests
and the database smoke test pass. No advisory is suppressed by the Python audit.

When a release is unavailable, record the remaining advisory and its exposure
in the pull request. Keep the release blocked until the dependency is repaired
or replaced and the checks pass. Never infer production health from CI alone.
