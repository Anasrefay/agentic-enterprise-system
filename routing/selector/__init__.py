"""Learned routing selector.

Pipeline for one request:

    query text -> features -> hard masks  -> estimate success/cost
    per candidate -> rank by utility -> low confidence? -> rule-based fallback

Modules:
    hard_masks          which (state, candidate) pairs are not allowed
    features_stepwise   query-only and step-wise feature vectors
    model               success/cost estimators, ranking, fallback, predict_route
    evaluate            tuning, validation comparison, plots, cost ledger
    freeze              save/load the frozen model bundle
"""
