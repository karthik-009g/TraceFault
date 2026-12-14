"""TF052 local inference HTTP service with strict feature and model identity."""
from fastapi import FastAPI,HTTPException
from tracefault.ml_lab.data import FEATURES,feature_errors
from tracefault.ml_lab.model import Pipeline

def create_app(pipeline:Pipeline):
    if not isinstance(pipeline,Pipeline):raise ValueError("frozen model required")
    app=FastAPI(title="TraceFault synthetic ML inference")
    @app.post("/api/v1/predict")
    def predict(request:dict):
        if set(request)!={"model_sha256","row_id","features"} or request["model_sha256"]!=pipeline.sha256:
            raise HTTPException(422,"model or request identity mismatch")
        row_id=request["row_id"];features=request["features"]
        if type(row_id) is not str or not 0<len(row_id)<=128 or type(features) is not dict or set(features)!=set(FEATURES):
            raise HTTPException(422,"invalid feature schema")
        values=tuple(features[k] for k in FEATURES)
        if feature_errors(values):raise HTTPException(422,"invalid feature values")
        return {"row_id":row_id,**pipeline.predict(values),"target_kind":"LOCAL_LOGISTIC_REFERENCE",
                "provider_invocation":"NOT_APPLICABLE"}
    return app
