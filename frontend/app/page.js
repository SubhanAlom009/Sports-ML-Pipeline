"use client";

import { useState } from "react";

export default function Home() {
  const [file, setFile] = useState(null);
  const [loading, setLoading] = useState(false);
  const [downloadUrl, setDownloadUrl] = useState(null);
  const [preview, setPreview] = useState(null);
  const [fileHash, setFileHash] = useState(null);

  const handleFileChange = (e) => {
    if (e.target.files?.length) setFile(e.target.files[0]);
    setDownloadUrl(null);
    setPreview(null);
    setFileHash(null);
  };

  const handleUpload = async () => {
    if (!file) return alert("Please select a file!");
    setLoading(true);
    setPreview(null); // Clear any previous preview

    const formData = new FormData();
    formData.append("file", file);

    try {
      // First, transform and get preview
      const previewRes = await fetch("http://localhost:8000/transform-json", {
        method: "POST",
        body: formData,
      });
      if (!previewRes.ok) throw new Error("Transformation failed");

      const previewJson = await previewRes.json();

      // Check if the response contains an error
      if (previewJson.error) {
        throw new Error(previewJson.error);
      }

      // Validate the response structure
      if (!previewJson.columns || !previewJson.data) {
        throw new Error("Invalid response format from server");
      }

      setPreview(previewJson);
      setFileHash(previewJson.file_hash);

      // Then, prepare download (uses cached data)
      const formData2 = new FormData();
      formData2.append("file", file);

      const downloadRes = await fetch("http://localhost:8000/transform", {
        method: "POST",
        body: formData2,
      });
      if (!downloadRes.ok) throw new Error("Download preparation failed");

      const blob = await downloadRes.blob();
      const url = window.URL.createObjectURL(blob);
      setDownloadUrl(url);
    } catch (err) {
      console.error(err);
      alert(`Error processing file: ${err.message}`);
      setPreview(null); // Clear any partial preview data
      setDownloadUrl(null); // Clear any partial download data
    } finally {
      setLoading(false);
    }
  };

  const handleDownload = () => {
    if (!downloadUrl) return;
    const link = document.createElement("a");
    link.href = downloadUrl;
    link.download = file.name.includes(".xlsx")
      ? "Football_Data_Featured.xlsx"
      : "Football_Data_Featured.csv";
    document.body.appendChild(link);
    link.click();
    link.remove();
  };

  return (
    <div className="flex flex-col items-center justify-center min-h-screen bg-gradient-to-br from-blue-100 to-purple-200">
      <div className="bg-white shadow-xl rounded-2xl p-10 w-full max-w-4xl flex flex-col items-center">
        <h1 className="text-3xl font-extrabold mb-8 text-center text-blue-700 drop-shadow">
          Sports Data Transformer
        </h1>

        <input
          type="file"
          accept=".csv,.xlsx"
          onChange={handleFileChange}
          className="mb-6 block w-full text-sm text-gray-700
            file:mr-4 file:py-2 file:px-4
            file:rounded-full file:border-0
            file:text-sm file:font-semibold
            file:bg-blue-50 file:text-blue-700
            hover:file:bg-blue-100 transition"
        />

        <div className="flex justify-center w-full">
          <button
            onClick={handleUpload}
            className="px-8 py-3 bg-gradient-to-r from-blue-600 to-purple-600 text-white rounded-full font-semibold shadow-lg hover:from-blue-700 hover:to-purple-700 transition disabled:opacity-60"
            disabled={loading || !file}
          >
            {loading ? (
              <span className="flex items-center gap-2">
                <svg
                  className="animate-spin h-5 w-5 text-white"
                  viewBox="0 0 24 24"
                >
                  <circle
                    className="opacity-25"
                    cx="12"
                    cy="12"
                    r="10"
                    stroke="currentColor"
                    strokeWidth="4"
                    fill="none"
                  />
                  <path
                    className="opacity-75"
                    fill="currentColor"
                    d="M4 12a8 8 0 018-8v4a4 4 0 00-4 4H4z"
                  />
                </svg>
                Transforming Dataset...
              </span>
            ) : (
              "Upload & Transform File"
            )}
          </button>
        </div>

        {/* Preview only shows after transformation is complete */}
        {preview && preview.columns && preview.data && !loading && (
          <div className="w-full overflow-auto mt-8 border rounded-lg shadow-inner">
            <div className="bg-green-50 border-green-200 border-l-4 p-4 mb-4">
              <div className="flex">
                <div className="ml-3">
                  <p className="text-sm text-green-700 font-medium">
                    ✅ Transformation Complete! Preview of first 5 rows:
                  </p>
                </div>
              </div>
            </div>
            <table className="min-w-full border-collapse">
              <thead className="bg-blue-100 sticky top-0">
                <tr>
                  {preview.columns.map((col) => (
                    <th
                      key={col}
                      className="px-2 py-1 border-b text-xs font-bold text-blue-800"
                    >
                      {col}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {preview.data.map((row, i) => (
                  <tr
                    key={i}
                    className={i % 2 === 0 ? "bg-white" : "bg-blue-50"}
                  >
                    {preview.columns.map((col) => (
                      <td
                        key={col}
                        className="px-2 py-1 border-b text-xs text-gray-700"
                      >
                        {row[col]}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="text-center text-xs text-gray-500 py-2">
              Showing first 5 rows of {preview.columns.length} columns
            </div>
          </div>
        )}

        {downloadUrl && !loading && (
          <button
            onClick={handleDownload}
            className="mt-6 px-8 py-3 bg-gradient-to-r from-green-500 to-green-700 text-white rounded-full font-semibold shadow-lg hover:from-green-600 hover:to-green-800 transition"
          >
            📥 Download Transformed File
          </button>
        )}

        <p className="mt-6 text-xs text-gray-400 text-center">
          Upload your data file (.csv or .xlsx).
          <br />
          The transformed dataset will be available for download after
          processing.
        </p>
      </div>
    </div>
  );
}
