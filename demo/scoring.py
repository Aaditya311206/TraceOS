"""Diagnostic metrics over measured, qualified cases and abstentions."""
from collections import Counter


def scores(labels):
    c=Counter(labels)
    total=sum(c.values())
    if set(c) - {"true_positive", "true_negative", "false_positive", "false_negative", "inconclusive"}:
        raise ValueError("unknown diagnostic verdict")
    predicted=c["true_positive"]+c["false_positive"]
    positives=c["true_positive"]+c["false_negative"]
    qualified=total-c["inconclusive"]
    correct=c["true_positive"]+c["true_negative"]
    return dict(counts={k:c[k] for k in ("true_positive","true_negative","false_positive","false_negative","inconclusive")},
                total=total,qualified=qualified,coverage=qualified/total if total else None,
                precision=c["true_positive"]/predicted if predicted else None,
                recall_among_qualified=c["true_positive"]/positives if positives else None,
                correctness_among_qualified=correct/qualified if qualified else None)
