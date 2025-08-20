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
    allow_origins=["*"],  # in prod, replace "*" with your frontend URL
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def read_excel_file(contents):
    """Helper function to read Excel file with fallback sheet names"""
    try:
        # Try "Raw Data" first
        return pd.read_excel(BytesIO(contents), sheet_name="Raw Data")
    except ValueError:
        try:
            # If "Raw Data" doesn't exist, try the first sheet
            return pd.read_excel(BytesIO(contents), sheet_name=0)
        except Exception as e:
            # If that fails too, try without specifying sheet name
            return pd.read_excel(BytesIO(contents))

def transform_data(df):
    """Common function to transform the dataframe"""
    # --- Football Feature Generation ---
    # Columns to exclude
    exclude_cols = {"Div", "Date", "Referee", "HTR", "HTHG", "HTAG","Time", "Incremental_ID"}
    numeric_cols = [c for c in df.select_dtypes(include="number").columns if c not in exclude_cols]

    # Rolling windows
    windows = [5, 15, 38]
    all_features = []

    for team_col in ["HomeTeam", "AwayTeam"]:
        for col in numeric_cols:
            for w in windows:
                new_col = f"{col}_L{w}"
                df[new_col] = (
                    df.groupby(team_col)[col]
                      .apply(lambda x: x.shift().rolling(w, min_periods=1).mean())
                      .reset_index(level=0, drop=True)
                )
                df[new_col] = df[new_col].fillna(0)
                all_features.append(new_col)
    
    return df

def get_file_hash(contents, filename):
    """Generate a hash for the file contents + filename"""
    file_info = contents + filename.encode()
    return hashlib.md5(file_info).hexdigest()

@app.get("/")
async def root():
    return {"message": "Welcome to the Sports ML Pipeline API!"}

@app.post("/transform-json")
async def transform_json(file: UploadFile = File(...)):
    # Read uploaded file into Pandas
    contents = await file.read()
    file_hash = get_file_hash(contents, file.filename)
    
    # Check if we already have this file transformed in cache
    if file_hash in cache:
        df = cache[file_hash]['dataframe']
    else:
        # Read the file based on extension
        if file.filename.endswith(".xlsx"):
            df = read_excel_file(contents)
        else:
            df = pd.read_csv(BytesIO(contents))
        
        # Transform the data
        df = transform_data(df)
        
        # Cache the result
        cache[file_hash] = {
            'dataframe': df,
            'timestamp': time.time(),
            'filename': file.filename,
            'is_xlsx': file.filename.endswith(".xlsx")
        }
    
    # Return first 5 rows as JSON for preview
    preview_df = df.head(5)
    
    # Clean data for JSON serialization - replace NaN and infinite values with 0
    preview_df = preview_df.replace([np.inf, -np.inf], 0)
    preview_df = preview_df.fillna(0)
    
    return {
        "file_hash": file_hash,  # Return hash for frontend to use in download
        "columns": list(preview_df.columns),
        "data": preview_df.to_dict("records")
    }

@app.post("/transform")
async def transform(file: UploadFile = File(...)):
    # Read uploaded file into Pandas
    contents = await file.read()
    file_hash = get_file_hash(contents, file.filename)
    
    # Check if we already have this file transformed in cache
    if file_hash in cache:
        df = cache[file_hash]['dataframe']
        original_filename = cache[file_hash]['filename']
        is_xlsx = cache[file_hash]['is_xlsx']
    else:
        # Read and transform the data (fallback if not in cache)
        if file.filename.endswith(".xlsx"):
            df = read_excel_file(contents)
            is_xlsx = True
        else:
            df = pd.read_csv(BytesIO(contents))
            is_xlsx = False
        
        df = transform_data(df)
        original_filename = file.filename

    # --- Save transformed file to memory ---
    output = BytesIO()
    if is_xlsx:
        df.to_excel(output, index=False)
        output.seek(0)
        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=Football_Data_Featured.xlsx"}
        )
    else:
        df.to_csv(output, index=False)
        output.seek(0)
        return StreamingResponse(
            output,
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=Football_Data_Featured.csv"}
        )

# Optional: Cleanup old cache entries
def cleanup_cache():
    """Remove cache entries older than 1 hour"""
    current_time = time.time()
    keys_to_remove = [k for k, v in cache.items() if current_time - v['timestamp'] > 3600]
    for key in keys_to_remove:
        del cache[key]