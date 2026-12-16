"""E1 tax workbench: versioned return templates, filing-basis versions,
human-registered filing/payment receipts and recomputable variance runs.

The workbench never contacts an e-tax bureau, never files a return, never pays
tax and never invents a receipt.  Every external fact (filing receipt, payment
receipt) is entered by a person and bound to a confirmed return; amounts come
from the reviewed tax workpaper (deterministic engine) and the frozen template
and basis versions effective for the period.
"""
