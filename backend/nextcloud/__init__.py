# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Raw NextCloud WebDAV clients (workspace files + the global library).

Headless: the REST API, scripts and tests use them with no UI runtime.

Note: ``backend/workspace/storage.py`` (fsspec/webdav4) is the strategic
storage seam for workspace file I/O. These clients are deliberately NOT
unified with it yet; convergence is a later phase.
"""

from backend.nextcloud.client import (
    NextcloudClient,
    create_client_from_env,
    quick_read_timeseries,
)
from backend.nextcloud.global_client import (
    NextcloudGlobalClient,
    get_global_nextcloud_client,
)

__all__ = [
    "NextcloudClient",
    "NextcloudGlobalClient",
    "create_client_from_env",
    "get_global_nextcloud_client",
    "quick_read_timeseries",
]
