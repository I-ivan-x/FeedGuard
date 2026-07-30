from __future__ import annotations

import numpy as np
import pandas as pd

from feedguard.matching.features import PairFeatureExtractor, e0_scores


def test_features_reward_same_model_and_penalize_brand_conflict() -> None:
    frame = pd.DataFrame(
        [
            {
                "title_left": "Sony WH-1000XM5 headphones",
                "title_right": "Sony WH1000XM5 wireless headphones",
                "description_left": "noise cancelling",
                "description_right": "noise cancelling",
                "brand_left": "Sony",
                "brand_right": "Sony",
                "price_left": "399",
                "price_right": "398",
                "priceCurrency_left": "USD",
                "priceCurrency_right": "USD",
            },
            {
                "title_left": "Sony WH-1000XM5 headphones",
                "title_right": "Sony WH1000XM4 wireless headphones",
                "description_left": "noise cancelling",
                "description_right": "noise cancelling",
                "brand_left": "Sony",
                "brand_right": "CounterfeitCo",
                "price_left": "399",
                "price_right": "120",
                "priceCurrency_left": "USD",
                "priceCurrency_right": "USD",
            },
        ]
    )
    extractor = PairFeatureExtractor().fit(frame)
    features = extractor.transform(frame)
    scores = e0_scores(frame, features)
    assert features.shape == (2, 11)
    assert np.isfinite(features).all()
    assert scores[0] > scores[1]
