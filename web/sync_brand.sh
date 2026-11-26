#!/bin/sh
# Copies the brand assets (read-only source: brand) into the dashboard's static directory.
set -e
cd "$(dirname "$0")"
mkdir -p static/brand
cp ../brand/tokens.css ../brand/logo.js ../brand/index.html ../brand/contrast.json static/brand/
cp -r ../brand/logo ../brand/icons static/brand/
echo "brand assets copied to static/brand/"
