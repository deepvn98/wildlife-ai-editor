"""AI Sound Designer (local, offline). Independent of the 13-step editing pipeline.

Pieces built so far (no Premiere access, no UI):
  taxonomy - folder/file-name -> sound classes and species
  library  - scans an SFX folder, measures each file, caches an index
  policy   - turns analysed picture events into an automatic cue plan (place / skip, with the reason for every decision)
"""
