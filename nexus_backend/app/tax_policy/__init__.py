"""E4 versioned tax policy library and deterministic, citation-only Q&A.

The library stores approved policy entries with effective ranges and authority
citations.  The Q&A path reads only this library (and the registered taxpayer
profile) and refuses when the question lacks a period, taxpayer, tax kind or
matching entry.  No model participates in choosing rates and no tax amount is
computed here; nothing contacts an e-tax bureau.
"""
