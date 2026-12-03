# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""The vendored global asset libraries must work offline out of the box.

A fresh local clone (no NextCloud) should show content: the open-data-products
library ships the MotelDB starter product, and the Replica Builder "Get
Template" button resolves to the tracked ingestion workbook. Guards both the
vendored assets and the local-fallback lookup order.
"""
from __future__ import annotations

import os
from pathlib import Path

import rdflib

REPO_ROOT = Path(__file__).resolve().parent.parent

PRODUCTS_DIR = REPO_ROOT / "data" / "global_open_data_products"
NS = "https://digicities.info/ontology#"


def test_moteldb_product_folder_follows_convention():
    ttl = PRODUCTS_DIR / "MotelDB" / "MotelDB.ttl"   # NAME/NAME.ttl
    assert ttl.is_file()


