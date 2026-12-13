# Print Shop Tools

Run:  `pip install -r requirements.txt`  then  `python main.py`

| File | Feature |
|---|---|
| main.py | Entry point |
| printshop/main_window.py | Main window (tabs, lists, preview, shared actions) |
| printshop/config.py | Imports, colours, constants |
| printshop/utils.py | Shared helpers + password dialog |
| printshop/editors.py | Crop editors |
| printshop/drag_reorder.py | Drag-to-reorder animation |
| printshop/features/id_card.py, card_detection.py | ID Card Printer |
| printshop/features/images_to_pdf.py | Images -> PDF |
| printshop/features/passport_photos.py | Passport Photos (3.5 × 4.5 cm, 4–20 copies, 1 cm sheet border) |
| printshop/features/signature.py | Signature Verification |
| printshop/features/pdf_cleanup.py | PDF Clean Up |
| printshop/features/edit_pdf.py | Edit PDF |
| printshop/features/merge_pdf.py | Merge PDF |
| printshop/features/rotate_pdf.py | Rotate PDF |
| printshop/features/remove_pages.py | Remove Pages |
| printshop/features/page_tools.py | Shared engine for Rotate / Remove |
