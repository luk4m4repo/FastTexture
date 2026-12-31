# Manual Gemini web mode

Manual mode gives you the cheap Gemini-web route without fragile browser automation or credential sharing.

## 1. Choose `web`

Create or configure a run with `provider: web`. In this mode FastTexture will not make paid image-generation calls.

## 2. Export jobs

CLI:

```powershell
fasttexture web-jobs <run-id>
```

UI: open **Web Queue** and choose **Prepare jobs**.

Each view receives a folder similar to:

```text
web_jobs/<run-id>/back_left/
  prompt.txt
  references/
    01_style_sheet.png
    02_clay_back_left.png
    03_previous_view.png
  README.md
  save_here.txt
```

## 3. Generate in Gemini web

For each job:

1. Open Gemini web in your own browser and sign in yourself.
2. Upload the reference images in the order shown.
3. Paste `prompt.txt` exactly.
4. Check that the silhouette, framing, materials and markings match the job.
5. Download the result into the run's import inbox using the expected view filename.

Do not ask FastTexture to automate login, CAPTCHA, cookie extraction or web scraping. Those are intentionally out of scope.

## 4. Import and validate

```powershell
fasttexture import-web <run-id>
```

The importer checks file type, dimensions and registration. Accepted images continue to PBR and baking; mismatches are rejected or marked for review just like API results.

## 5. Iterate

Use `retry <view> --note "..."` to update the job prompt. Only the affected view and its downstream PBR/bake become stale. Existing accepted views stay locked unless you unlock them.
