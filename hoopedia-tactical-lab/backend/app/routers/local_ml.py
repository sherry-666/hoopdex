"""Local Spatiotemporal Tactical ML endpoints (status, feature inspection, on-device training)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Possession
from app.pipeline.local_tactical_ml import (
    _collect_features_for_possession,
    get_local_ml_status,
    predict_local_tactical_ml,
    train_local_tactical_models,
)

router = APIRouter(prefix="/api/local-ml", tags=["local_ml"])


@router.get("/status")
def local_ml_status(db: Session = Depends(get_db)) -> dict[str, Any]:
    return get_local_ml_status(db)


@router.post("/train")
def local_ml_train(db: Session = Depends(get_db)) -> dict[str, Any]:
    return train_local_tactical_models(db)


@router.get("/features/{possession_id}")
def local_ml_features(possession_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    poss = db.get(Possession, possession_id)
    if not poss:
        raise HTTPException(status_code=404, detail="Possession not found")
    feats = _collect_features_for_possession(db, poss)
    preds = predict_local_tactical_ml(feats)
    return {
        "possession_id": possession_id,
        "feature_count": len(feats),
        "features": feats,
        "local_ml_prediction": preds,
    }
