import json
import shutil
import subprocess
from pathlib import Path

import pytest

MAP_UTILS_JS = Path(__file__).resolve().parent.parent / "frontend" / "static" / "js" / "mapUtils.js"


def test_osm_tiles_send_the_origin_as_referrer():
    """OSM blocks tiles without a referrer, which Home Assistant's no-referrer policy would strip."""
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node not installed")
    script = f"""
    global.window = {{}};
    global.L = {{ tileLayer: (url, options) => ({{ url, options, addTo() {{ return this; }} }}) }};
    require({json.dumps(str(MAP_UTILS_JS))});
    const layers = [window.mapUtils.addOsmTileLayer({{}}), window.mapUtils.createBaseLayers().streets];
    console.log(JSON.stringify(layers));
    """
    proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    for layer in json.loads(proc.stdout):
        assert "tile.openstreetmap.org" in layer["url"]
        assert layer["options"]["referrerPolicy"] == "strict-origin-when-cross-origin"
