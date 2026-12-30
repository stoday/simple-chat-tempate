"""Run generated Python with the bundled font available to Matplotlib."""

import os
import json
import runpy
import sys
from importlib.machinery import PathFinder, SourceFileLoader
from pathlib import Path
from weakref import WeakSet


_saved = WeakSet()


def save_figure(figure, *args, **kwargs):
    if figure in _saved and not figure.stale:
        return
    if not (figure.axes or figure.texts or figure.images or figure.patches or figure.artists):
        return
    root = Path(os.environ["CHAT_UPLOAD_ROOT"])
    index = 1
    while (path := root / f"chart-{index}.png").exists() or Path(path.name).exists():
        index += 1
    figure.savefig(path, format="png", bbox_inches="tight")


def save_open_figures(*args, **kwargs):
    if "matplotlib.pyplot" in sys.modules:
        from matplotlib._pylab_helpers import Gcf

        for manager in Gcf.get_all_fig_managers():
            save_figure(manager.canvas.figure)


class FigureLoader(SourceFileLoader):
    def exec_module(self, module):
        super().exec_module(module)
        if module.__name__ == "matplotlib.pyplot":
            module.show = save_open_figures
            return

        original_save = module.Figure.savefig

        def savefig(figure, fname, *args, **kwargs):
            result = original_save(figure, fname, *args, **kwargs)
            # A buffer used internally by a library isn't a downloadable file.
            if isinstance(fname, (str, os.PathLike)):
                path = Path(fname).resolve()
                if any(path.is_relative_to(root) for root in (Path.cwd(), Path(os.environ["CHAT_UPLOAD_ROOT"]))):
                    _saved.add(figure)
                    figure.stale = False
            return result

        module.Figure.savefig = savefig
        module.Figure.show = save_figure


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
        if fullname not in {"matplotlib", "matplotlib.figure", "matplotlib.pyplot"}:
            return None
        spec = PathFinder.find_spec(fullname, path, target)
        if spec is not None and isinstance(spec.loader, SourceFileLoader):
            loader = ChartFontLoader if fullname == "matplotlib" else FigureLoader
            spec.loader = loader(fullname, spec.loader.path)
        return spec


def load_sql_result(ref):
    import pandas as pd

    if not isinstance(ref, str) or ref not in _tables:
        raise ValueError("查詢代號不存在或已過期。")
    return pd.read_parquet(_tables[ref], engine="pyarrow")


def export_sql_excel(ref, filename="報表.xlsx"):
    import pandas as pd

    name = Path(filename)
    if name.name != filename or name.suffix.lower() != ".xlsx":
        raise ValueError("請只提供 .xlsx 檔名，不含目錄。")
    data = load_sql_result(ref)
    if len(data) > 1048575 or len(data.columns) > 16384:
        raise ValueError("超出 Excel 單一工作表限制，請分批匯出。")
    path = Path(os.environ["CHAT_UPLOAD_ROOT"]) / filename
    options = {"strings_to_formulas": False, "strings_to_urls": False}
    with pd.ExcelWriter(path, engine="xlsxwriter", engine_kwargs={"options": options}) as writer:
        data.to_excel(writer, index=False)
    return str(path)


if __name__ == "__main__":
    _tables = json.loads(os.environ.pop("HERANCHAT_SQL_RESULTS", "{}"))
    script = Path(sys.argv.pop(1)).resolve()
    sys.path[0] = str(script.parent)
    sys.meta_path.insert(0, ChartFontFinder())
    runpy.run_path(str(script), run_name="__main__", init_globals={
        "load_sql_result": load_sql_result, "export_sql_excel": export_sql_excel,
    })
    save_open_figures()
