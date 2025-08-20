# main.py
from fastapi import FastAPI, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
import pandas as pd
import numpy as np
from io import BytesIO
from fastapi.responses import StreamingResponse
import hashlib
import time

app = FastAPI()

# Simple in-memory cache for transformed data
cache = {}

# Allow Next.js frontend to talk to FastAPI
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # in prod, replace "*" with your frontend URL(s)
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def read_excel_file(contents: bytes) -> pd.DataFrame:
    """Helper function to read Excel file with fallback sheet names"""
    try:
        return pd.read_excel(BytesIO(contents), sheet_name="Raw Data", engine="openpyxl")
    except Exception:
        try:
            return pd.read_excel(BytesIO(contents), sheet_name=0, engine="openpyxl")
        except Exception:
            return pd.read_excel(BytesIO(contents), engine="openpyxl")


def transform_data(df: pd.DataFrame) -> pd.DataFrame:
    """
    Transform the raw match-level dataframe into one augmented with rolling sums.
    IMPORTANT: This version does NOT use any Date column — ordering is purely based on
    Incremental_ID (or original row order when Incremental_ID is missing).
    """

    # Create a stable internal RowID for chronological calculations based on current row order.
    # Do NOT modify or rely on existing Incremental_ID for ordering to avoid mismatches.
    df = df.reset_index(drop=False).rename(columns={"index": "_row_index"})
    df["RowID"] = df["_row_index"].astype(int) + 1
    df = df.drop(columns=["_row_index"])  # minimize accidental column shifts

    # Keep original column order so we can append new columns afterwards
    original_cols = list(df.columns)

    # common windows
    windows = [5, 15, 38]

    # stat pairs (home_col, away_col)
    stat_pairs = [
        ("FTHG", "FTAG"),
        ("HTHG", "HTAG"),
        ("HS", "AS"),
        ("HST", "AST"),
        ("HF", "AF"),
        ("HC", "AC"),
        ("HY", "AY"),
        ("HR", "AR"),
    ]

    # only keep pairs present in the dataframe
    available_pairs = [(h, a) for (h, a) in stat_pairs if h in df.columns and a in df.columns]
    print(f"[transform_data] Processing {len(available_pairs)} stat pairs: {available_pairs}")

    # Normalize team names to avoid merge mismatches due to stray whitespace/casing
    if "HomeTeam" in df.columns:
        df["HomeTeam"] = df["HomeTeam"].apply(lambda x: str(x).strip() if pd.notna(x) else "")
    if "AwayTeam" in df.columns:
        df["AwayTeam"] = df["AwayTeam"].apply(lambda x: str(x).strip() if pd.notna(x) else "")

    # Build team-match table: one row per team per match.
    team_rows = []
    for _, row in df.iterrows():
        match_id = row["RowID"]
        home_team = str(row.get("HomeTeam") or "").strip()
        away_team = str(row.get("AwayTeam") or "").strip()

        # Home row
        tr_home = {"MatchID": match_id, "Team": home_team, "Opponent": away_team, "IsHome": True}
        # Away row
        tr_away = {"MatchID": match_id, "Team": away_team, "Opponent": home_team, "IsHome": False}

        for home_col, away_col in available_pairs:
            stat_key = home_col  # canonical stat key inside team table (use home column name)
            home_val = row.get(home_col, 0)
            away_val = row.get(away_col, 0)

            # coerce missing to 0
            if pd.isna(home_val):
                home_val = 0
            if pd.isna(away_val):
                away_val = 0

            tr_home[stat_key] = home_val
            tr_away[stat_key] = away_val

        team_rows.append(tr_home)
        team_rows.append(tr_away)

    team_df = pd.DataFrame(team_rows)

    # Keep row order stable; we'll sort only within each team just before rolling calc
    # (Do not sort columns)

    # stat keys (canonical home col names)
    stat_keys = [h for (h, a) in available_pairs]

    # ensure numeric
    for sk in stat_keys:
        if sk not in team_df.columns:
            team_df[sk] = 0.0
        vals = pd.to_numeric(team_df[sk], errors="coerce").to_numpy()
        vals = np.nan_to_num(vals, nan=0.0, posinf=0.0, neginf=0.0)
        team_df[sk] = vals.astype(float)

    # prepare rolling columns in team_df
    for sk in stat_keys:
        for w in windows:
            team_df[f"{sk}_L{w}"] = 0.0

    # compute rolling sums per team using MatchID order (exclude current match)
    grouped = team_df.groupby("Team", sort=False)
    pieces = []
    for team, g in grouped:
        # Sort within team by MatchID to ensure chronological rolling (doesn't affect final column order)
        g = g.sort_values("MatchID").reset_index(drop=True)
        vals_dict = {}
        for sk in stat_keys:
            vals = g[sk].astype(float).values
            cumsum = np.concatenate(([0.0], np.cumsum(vals)))
            for w in windows:
                arr = []
                for i in range(len(vals)):
                    start = max(0, i - w)
                    s = float(cumsum[i] - cumsum[start])  # exclude current index i
                    arr.append(s)
                g[f"{sk}_L{w}"] = arr
        pieces.append(g)

    team_roll = pd.concat(pieces, axis=0).reset_index(drop=True)

    # Prepare roll-cols (these are named like FTHG_L5 etc.)
    roll_cols = [f"{sk}_L{w}" for sk in stat_keys for w in windows]

    # Home merge (match-level rolling values for the HomeTeam)
    home_rows = team_roll[team_roll["IsHome"] == True][["MatchID", "Team"] + roll_cols].copy()
    # Merge home rolling values into df on (Incremental_ID, HomeTeam) == (MatchID, Team)
    merged = df.merge(
        home_rows,
        how="left",
        left_on=["RowID", "HomeTeam"],
        right_on=["MatchID", "Team"],
        suffixes=("", "_home"),
    )

    # Away merge: rename home-canonical roll_cols to away column names (FTAG_L5 etc.)
    away_rename_map = {}
    for home_col, away_col in available_pairs:
        for w in windows:
            away_rename_map[f"{home_col}_L{w}"] = f"{away_col}_L{w}"

    away_rows = team_roll[team_roll["IsHome"] == False][["MatchID", "Team"] + roll_cols].copy()
    # Remap columns to away names without using rename typing that confuses linter
    new_cols_mapped = [away_rename_map.get(c, c) for c in away_rows.columns]
    away_rows_renamed = away_rows.copy()
    away_rows_renamed.columns = new_cols_mapped

    merged = merged.merge(
        away_rows_renamed,
        how="left",
        left_on=["RowID", "AwayTeam"],
        right_on=["MatchID", "Team"],
        suffixes=("", "_away"),
    )

    # Build desired new columns order: for each pair, home columns then away columns
    new_cols = []
    for (home_col, away_col) in available_pairs:
        for w in windows:
            new_cols.append(f"{home_col}_L{w}")  # e.g., FTHG_L5
        for w in windows:
            new_cols.append(f"{away_col}_L{w}")  # e.g., FTAG_L5

    # Ensure all expected new columns exist and NaNs -> 0
    for c in new_cols:
        if c not in merged.columns:
            merged[c] = 0.0
        else:
            merged[c] = merged[c].fillna(0.0)

    # Final column ordering: original columns first, then new_cols
    # Drop internal merge helper columns if they slipped in
    for tmp_col in ["RowID", "MatchID", "Team"]:
        if tmp_col in merged.columns and tmp_col not in original_cols:
            pass  # they will be excluded by final reindex

    final_original_cols = [c for c in original_cols if c in merged.columns]
    final_cols = final_original_cols + [c for c in new_cols if c not in final_original_cols]

    merged = merged.reindex(columns=final_cols)

    print(f"[transform_data] Transformation completed. Added {len(new_cols)} rolling stat columns.")
    return merged


def get_file_hash(contents: bytes, filename: str) -> str:
    file_info = contents + filename.encode()
    return hashlib.md5(file_info).hexdigest()


@app.get("/")
async def root():
    return {"message": "Welcome to the Sports ML Pipeline API (no-date ordering)!"}


@app.post("/transform-json")
async def transform_json(file: UploadFile = File(...)):
    try:
        print(f"Starting transform-json for file: {file.filename}")
        contents = await file.read()
        file_hash = get_file_hash(contents, file.filename)

        if file_hash in cache:
            print("[transform-json] Using cached transformation")
            df = cache[file_hash]["dataframe"]
        else:
            print(f"[transform-json] Reading file: {file.filename}")
            if file.filename.lower().endswith((".xlsx", ".xls")):
                df = read_excel_file(contents)
            else:
                df = pd.read_csv(BytesIO(contents))

            print(f"[transform-json] Loaded {len(df)} rows, {len(df.columns)} columns")
            print("[transform-json] Starting transformation...")
            df = transform_data(df)
            print("[transform-json] Transformation completed!")

            cache[file_hash] = {
                "dataframe": df,
                "timestamp": time.time(),
                "filename": file.filename,
                "is_xlsx": file.filename.lower().endswith((".xlsx", ".xls")),
            }

        preview_df = df.head(5)
        preview_df = preview_df.replace([np.inf, -np.inf], 0)
        preview_df = preview_df.fillna(0)

        print(f"[transform-json] Returning preview with {len(preview_df.columns)} columns")
        return {"file_hash": file_hash, "columns": list(preview_df.columns), "data": preview_df.to_dict("records")}
    except Exception as e:
        print(f"[transform-json] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": str(e)}


@app.post("/transform")
async def transform(file: UploadFile = File(...)):
    try:
        print(f"Starting transform for file: {file.filename}")
        contents = await file.read()
        file_hash = get_file_hash(contents, file.filename)

        if file_hash in cache:
            print("[transform] Using cached transformation for download")
            df = cache[file_hash]["dataframe"]
            is_xlsx = cache[file_hash]["is_xlsx"]
        else:
            print("[transform] Cache miss - transforming for download")
            if file.filename.lower().endswith((".xlsx", ".xls")):
                df = read_excel_file(contents)
                is_xlsx = True
            else:
                df = pd.read_csv(BytesIO(contents))
                is_xlsx = False

            df = transform_data(df)

        print(f"[transform] Preparing download with {len(df)} rows, {len(df.columns)} columns")

        output = BytesIO()
        if is_xlsx:
            df.to_excel(output, index=False)
            output.seek(0)
            return StreamingResponse(
                output,
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": "attachment; filename=Football_Data_Featured.xlsx"},
            )
        else:
            df.to_csv(output, index=False)
            output.seek(0)
            return StreamingResponse(
                output,
                media_type="text/csv",
                headers={"Content-Disposition": "attachment; filename=Football_Data_Featured.csv"},
            )
    except Exception as e:
        print(f"[transform] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": str(e)}


# Optional: cleanup of stale cache entries
def cleanup_cache():
    current_time = time.time()
    keys_to_remove = [k for k, v in cache.items() if current_time - v["timestamp"] > 3600]
    for key in keys_to_remove:
        del cache[key]
