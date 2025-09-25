import re
from functools import lru_cache

import pandas as pd
import streamlit as st
import altair as alt


# -----------------------------
# Page setup
# -----------------------------
st.set_page_config(page_title="연령별 인구현황 대시보드", layout="wide", page_icon="👥")
st.title("연령별 인구현황 대시보드")
st.caption("데이터: 통계청 월간 연령별 인구현황 (남녀구분/남녀합계)")


# -----------------------------
# Utilities
# -----------------------------
def try_read_csv(path: str) -> pd.DataFrame:
    """Try multiple encodings commonly used for Korean CSVs."""
    encodings = ["cp949", "euc-kr", "utf-8-sig", "utf-8"]
    last_err = None
    for enc in encodings:
        try:
            return pd.read_csv(path, encoding=enc)
        except Exception as err:
            last_err = err
    raise RuntimeError(f"CSV 읽기 실패: {path}: {last_err}")


def normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Trim quotes/whitespace from column names."""
    new_cols = []
    for c in df.columns:
        if isinstance(c, str):
            c2 = c.strip().strip('"').strip("'")
            new_cols.append(c2)
        else:
            new_cols.append(c)
    df.columns = new_cols
    return df


def detect_region_column(df: pd.DataFrame) -> str:
    """Heuristically pick the region column (usually the first column)."""
    # Prefer a column that includes any of these hints
    preferred_keywords = ["행정구역", "행정구역별", "시도", "시\u00b7도", "지역", "광역", "구분"]
    text_cols = [c for c in df.columns if isinstance(c, str)]
    for kw in preferred_keywords:
        for c in text_cols:
            if kw in c:
                return c
    # fallback: first column
    return df.columns[0]


def extract_age_from_col(col_name: str) -> int | None:
    """Extract integer age from a column header.
    Robust to mojibake: picks the last 1-3 digit group anywhere in the header.
    Examples: '2025.._.._0..' -> 0, '..._100세 이상' -> 100, '80' -> 80.
    """
    if not isinstance(col_name, str):
        return None
    s = col_name
    # Prefer forms like '100세' or '100 세'
    m = re.search(r"(\d{1,3})\s*세", s)
    if m:
        try:
            age_val = int(m.group(1))
            return age_val
        except ValueError:
            pass
    # Generic: use the last numeric group (1-3 digits) in the string
    nums = re.findall(r"(\d{1,3})", s)
    if nums:
        try:
            age_val = int(nums[-1])
            # Sanity bounds
            if 0 <= age_val <= 120:
                return age_val
        except ValueError:
            pass
    return None


def is_male_col(col_name: str) -> bool:
    return isinstance(col_name, str) and ("남" in col_name or "남자" in col_name)


def is_female_col(col_name: str) -> bool:
    return isinstance(col_name, str) and ("여" in col_name or "여자" in col_name)


@lru_cache(maxsize=1)
def load_data():
    df_by_sex = try_read_csv("202508_202508_연령별인구현황_월간_남녀구분.csv")
    df_total = try_read_csv("202508_202508_연령별인구현황_월간_남녀합계.csv")

    df_by_sex = normalize_columns(df_by_sex)
    df_total = normalize_columns(df_total)

    region_col_sex = detect_region_column(df_by_sex)
    region_col_total = detect_region_column(df_total)

    # Keep a clean region name
    df_by_sex.rename(columns={region_col_sex: "region"}, inplace=True)
    df_total.rename(columns={region_col_total: "region"}, inplace=True)

    # Identify age columns
    age_cols_male = [c for c in df_by_sex.columns if is_male_col(c) and extract_age_from_col(c) is not None]
    age_cols_female = [c for c in df_by_sex.columns if is_female_col(c) and extract_age_from_col(c) is not None]

    # Fallback: if sex keywords are not embedded in column headers, attempt split by position
    if len(age_cols_male) == 0 or len(age_cols_female) == 0:
        # Try to infer age columns from total file and then map in by-sex
        candidate_age_cols = [c for c in df_total.columns if extract_age_from_col(c) is not None]
        # In some sources, by-sex file uses the same age headers duplicated per sex sections.
        # We'll try to find two blocks of equal length.
        ages = sorted({extract_age_from_col(c) for c in candidate_age_cols if extract_age_from_col(c) is not None})
        # Attempt to find two contiguous blocks in by-sex df that match ages length
        numeric_cols = [c for c in df_by_sex.columns if extract_age_from_col(c) is not None]
        # Heuristic: split numeric_cols in half
        if len(numeric_cols) >= 2 * len(ages) and len(ages) > 0:
            half = len(numeric_cols) // 2
            left, right = numeric_cols[:half], numeric_cols[half:half + len(ages)]
            age_cols_male = left
            age_cols_female = right

    # Build tidy by-sex dataframe: columns → region, sex, age, population
    tidy_rows = []
    for _, row in df_by_sex.iterrows():
        region = str(row["region"]).strip()
        # Male
        for c in age_cols_male:
            age = extract_age_from_col(c)
            if age is None:
                continue
            val = pd.to_numeric(row[c], errors="coerce")
            if pd.notna(val):
                tidy_rows.append({"region": region, "sex": "남자", "age": age, "population": float(val)})
        # Female
        for c in age_cols_female:
            age = extract_age_from_col(c)
            if age is None:
                continue
            val = pd.to_numeric(row[c], errors="coerce")
            if pd.notna(val):
                tidy_rows.append({"region": region, "sex": "여자", "age": age, "population": float(val)})

    tidy_by_sex = pd.DataFrame(tidy_rows)

    # Total tidy
    total_rows = []
    total_age_cols = [c for c in df_total.columns if extract_age_from_col(c) is not None]
    for _, row in df_total.iterrows():
        region = str(row["region"]).strip()
        for c in total_age_cols:
            age = extract_age_from_col(c)
            if age is None:
                continue
            val = pd.to_numeric(row[c], errors="coerce")
            if pd.notna(val):
                total_rows.append({"region": region, "age": age, "population": float(val)})
    tidy_total = pd.DataFrame(total_rows)

    # Region list (exclude national totals that often include '전국' or codes in parentheses)
    def is_region_display(name: str) -> bool:
        if not isinstance(name, str):
            return False
        n = name.strip()
        if n == "" or n.startswith("전국"):
            return False
        return True

    regions = sorted({r for r in tidy_total["region"].unique() if is_region_display(r)})

    return tidy_by_sex, tidy_total, regions


def format_age_label(age: int) -> str:
    return "100세 이상" if age >= 100 else f"{age}세"


# -----------------------------
# Sidebar controls
# -----------------------------
tidy_by_sex, tidy_total, regions = load_data()

with st.sidebar:
    st.header("필터")
    selected_regions = st.multiselect("지역 선택", options=regions, default=regions[:1])
    min_age = int(min(tidy_total["age"].min(), 0))
    max_age = int(max(tidy_total["age"].max(), 100))
    age_range = st.slider("연령 범위", min_value=min_age, max_value=max_age, value=(0, 100), step=1)
    aggregate_regions = st.toggle("여러 지역 선택 시 합산 표시", value=True)


# -----------------------------
# Data filtering
# -----------------------------
def filter_data():
    if not selected_regions:
        return tidy_by_sex.iloc[0:0], tidy_total.iloc[0:0]
    if aggregate_regions:
        by_sex = (tidy_by_sex[tidy_by_sex["region"].isin(selected_regions)]
                  .groupby(["sex", "age"], as_index=False)["population"].sum())
        by_sex["region"] = ", ".join(selected_regions) + " (합산)"
        total = (tidy_total[tidy_total["region"].isin(selected_regions)]
                 .groupby(["age"], as_index=False)["population"].sum())
        total["region"] = ", ".join(selected_regions) + " (합산)"
    else:
        by_sex = tidy_by_sex[tidy_by_sex["region"].isin(selected_regions)].copy()
        total = tidy_total[tidy_total["region"].isin(selected_regions)].copy()
    # Apply age filter
    a0, a1 = age_range
    by_sex = by_sex[(by_sex["age"] >= a0) & (by_sex["age"] <= a1)]
    total = total[(total["age"] >= a0) & (total["age"] <= a1)]
    return by_sex, total


by_sex_view, total_view = filter_data()


# -----------------------------
# Population pyramid (Altair)
# -----------------------------
st.subheader("인구 피라미드")
if by_sex_view.empty:
    st.info("선택된 조건에 해당하는 데이터가 없습니다.")
else:
    # Prepare male negative values for mirrored bars
    pyramid_df = by_sex_view.copy()
    pyramid_df["population_display"] = pyramid_df.apply(
        lambda r: -r["population"] if r["sex"] == "남자" else r["population"], axis=1
    )
    # Add formatted labels
    pyramid_df["age_label"] = pyramid_df["age"].apply(format_age_label)

    base = alt.Chart(pyramid_df).transform_calculate(
        absPop="abs(datum.population_display)"
    )

    bar = base.mark_bar().encode(
        y=alt.Y("age:O", sort='-x', title="연령"),
        x=alt.X("population_display:Q", title="인구수", axis=alt.Axis(format=",")),
        color=alt.Color("sex:N", scale=alt.Scale(domain=["남자", "여자"], range=["#4C78A8", "#F58518"]), title="성별"),
        tooltip=[
            alt.Tooltip("sex", title="성별"),
            alt.Tooltip("age", title="연령", format=".0f"),
            alt.Tooltip("population", title="인구수", format=",")
        ],
    ).properties(height=500)

    # Center rule
    rule = alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(strokeDash=[4, 4], color="#888").encode(x="x")

    chart = (bar + rule).resolve_scale(x='independent')
    chart = chart.configure_axis(
        labelFont="Noto Sans KR, Nanum Gothic, Malgun Gothic, sans-serif",
        titleFont="Noto Sans KR, Nanum Gothic, Malgun Gothic, sans-serif"
    ).configure_legend(
        labelFont="Noto Sans KR, Nanum Gothic, Malgun Gothic, sans-serif",
        titleFont="Noto Sans KR, Nanum Gothic, Malgun Gothic, sans-serif"
    )
    st.altair_chart(chart, use_container_width=True)


# -----------------------------
# Extra view 1: 연령 분포 (선택 영역)
# -----------------------------
st.subheader("연령 분포 (합계)")
if total_view.empty:
    st.info("선택된 조건에 해당하는 데이터가 없습니다.")
else:
    total_view_sorted = total_view.sort_values(["region", "age"])  # stable x ordering
    line = alt.Chart(total_view_sorted).mark_line(point=True).encode(
        x=alt.X("age:Q", title="연령"),
        y=alt.Y("population:Q", title="인구수", axis=alt.Axis(format=",")),
        color=alt.Color("region:N", title="지역"),
        tooltip=[
            alt.Tooltip("region", title="지역"),
            alt.Tooltip("age", title="연령", format=".0f"),
            alt.Tooltip("population", title="인구수", format=",")
        ],
    ).properties(height=350)
    st.altair_chart(line.configure_axis(
        labelFont="Noto Sans KR, Nanum Gothic, Malgun Gothic, sans-serif",
        titleFont="Noto Sans KR, Nanum Gothic, Malgun Gothic, sans-serif"
    ), use_container_width=True)


# -----------------------------
# Extra view 2: 지역별 고령화 지표 히트맵
# -----------------------------
st.subheader("지역별 고령화 지표 (히트맵)")

def compute_ageing_index(df_total_all: pd.DataFrame) -> pd.DataFrame:
    """Compute simple ageing metrics per region using full data (not filtered by sidebar)."""
    # 0-14, 15-64, 65+
    bins = {
        "유소년(0-14)": (0, 14),
        "생산가능(15-64)": (15, 64),
        "고령(65+)": (65, 200),
    }
    rows = []
    for region, g in df_total_all.groupby("region"):
        counts = {}
        for k, (a0, a1) in bins.items():
            counts[k] = g[(g["age"] >= a0) & (g["age"] <= a1)]["population"].sum()
        youth, work, old = counts["유소년(0-14)"], counts["생산가능(15-64)"], counts["고령(65+)"]
        old_age_index = (old / work * 100) if work > 0 else None
        ageing_ratio = (old / youth * 100) if youth > 0 else None
        rows.append({
            "region": region,
            "유소년(0-14)": youth,
            "생산가능(15-64)": work,
            "고령(65+)": old,
            "노년부양비(고령/생산가능,%)": old_age_index,
            "고령화지수(고령/유소년,%)": ageing_ratio,
        })
    return pd.DataFrame(rows)


ageing_df = compute_ageing_index(tidy_total)

if not ageing_df.empty:
    heat_data = ageing_df.melt(id_vars=["region"], value_vars=["유소년(0-14)", "생산가능(15-64)", "고령(65+)"])
    heat = alt.Chart(heat_data).mark_rect().encode(
        x=alt.X("variable:N", title="지표"),
        y=alt.Y("region:N", sort="-x", title="지역"),
        color=alt.Color("value:Q", title="인구수", scale=alt.Scale(scheme="blues")),
        tooltip=[
            alt.Tooltip("region", title="지역"),
            alt.Tooltip("variable", title="지표"),
            alt.Tooltip("value", title="인구수", format=",")
        ],
    ).properties(height=400)
    st.altair_chart(heat.configure_axis(
        labelFont="Noto Sans KR, Nanum Gothic, Malgun Gothic, sans-serif",
        titleFont="Noto Sans KR, Nanum Gothic, Malgun Gothic, sans-serif"
    ), use_container_width=True)

    # Show summary table with key ratios
    ratio_table = ageing_df[["region", "노년부양비(고령/생산가능,%)", "고령화지수(고령/유소년,%)"]].sort_values(
        by="고령화지수(고령/유소년,%)", ascending=False
    )
    st.dataframe(ratio_table, use_container_width=True)
else:
    st.info("히트맵을 만들 수 있는 데이터가 없습니다.")


st.markdown("""
작동 팁:
- 왼쪽 사이드바에서 지역을 하나 이상 선택하고 연령 범위를 조절하세요.
- 여러 지역 선택 시 합산 토글로 합계/개별 비교를 전환할 수 있습니다.
""")



