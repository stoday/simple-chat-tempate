"""Run generated Python with the bundled font available to Matplotlib."""

import os
import runpy
import sys
from importlib.machinery import PathFinder, SourceFileLoader
from pathlib import Path


class ChartFontLoader(SourceFileLoader):
    def exec_module(self, module):
        super().exec_module(module)
        from matplotlib import font_manager

        font_path = os.environ["HERANCHAT_CHART_FONT"]
        font_manager.fontManager.addfont(font_path)
        fallback_family = font_manager.FontProperties(fname=font_path).get_name()

        # Keep the script's font selection, with a fallback for missing glyphs.
        # Text layout and rendering both use the resulting family list.
        set_family = font_manager.FontProperties.set_family

        def set_family_with_fallback(self, family):
            set_family(self, family)
            selected = self.get_family()
            if fallback_family not in selected:
                set_family(self, [*selected, fallback_family])

        font_manager.FontProperties.set_family = set_family_with_fallback


class ChartFontFinder:
    def find_spec(self, fullname, path=None, target=None):
        if fullname != "matplotlib":
            return None
        spec = PathFinder.find_spec(fullname, path, target)
        if spec is not None and isinstance(spec.loader, SourceFileLoader):
            spec.loader = ChartFontLoader(fullname, spec.loader.path)
        return spec


if __name__ == "__main__":
    script = Path(sys.argv.pop(1)).resolve()
    sys.path[0] = str(script.parent)
    sys.meta_path.insert(0, ChartFontFinder())
    runpy.run_path(str(script), run_name="__main__")
