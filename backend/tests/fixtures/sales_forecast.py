"""Synthetic forecast workload run by the chat Python tool in a subprocess."""

import json
import warnings

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error

warnings.filterwarnings("error", message="Glyph .* missing from font")
orders = load_sql_result(result_ref)
sales = orders.groupby("month")["units"].sum().sort_index()
assert len(sales) == 36 and len(orders) == 5400
dates = pd.date_range(sales.index.min(), periods=42, freq="MS")
assert sales.index.equals(dates[:36])

# At both forecast origins, all six lagged values come from the preceding year.
features = pd.DataFrame({
    "month_index": np.arange(len(dates)),
    "last_year": sales.reindex(dates).shift(12),
}, index=dates)
models = {
    "線性迴歸": LinearRegression(),
    "隨機森林": RandomForestRegressor(n_estimators=80, random_state=42, n_jobs=1),
}
metrics = {}
forecast = pd.DataFrame({"月份": dates[36:].strftime("%Y-%m")})
for name, model in models.items():
    model.fit(features.iloc[12:30], sales.iloc[12:30])
    predicted = model.predict(features.iloc[30:36])
    actual = sales.iloc[30:36]
    metrics[name] = {
        "MAE": mean_absolute_error(actual, predicted),
        "RMSE": root_mean_squared_error(actual, predicted),
        "R2": r2_score(actual, predicted),
    }
    model.fit(features.iloc[12:36], sales.iloc[12:36])
    forecast[name] = model.predict(features.iloc[36:])

fig, ax = plt.subplots(figsize=(10, 5))
ax.plot(sales.index, sales.values, label="實際銷售量")
for name in models:
    ax.plot(dates[36:], forecast[name], "--o", label=name + "預測")
ax.set(title="冷氣銷售量與未來六個月預測", xlabel="月份", ylabel="數量（台）")
ax.legend()
fig.tight_layout()
fig.savefig("./backend/chat_uploads/銷售預測.png")
plt.close(fig)
with pd.ExcelWriter("./backend/chat_uploads/銷售預測.xlsx", engine="xlsxwriter") as writer:
    forecast.to_excel(writer, sheet_name="未來六個月", index=False)
    pd.DataFrame.from_dict(metrics, orient="index").to_excel(writer, sheet_name="驗證誤差")
print(json.dumps(metrics, ensure_ascii=False, allow_nan=False))
