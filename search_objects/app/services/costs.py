from sqlalchemy import func, select

from app.extensions import db
from app.models import ObjectReplacement
from app.services.clock import utc_now
from app.services.usage import MONTH, period_start

# USD per million tokens: text input, image input and image output.
# From https://developers.openai.com/api/docs/models/gpt-image-2.5-sunburst.md (December 2026).
PRICES = {"gpt-image-2.5-sunburst": (5.0, 8.0, 30.0)}


def month_image_costs(store_ids: list[int]) -> dict[int, float | None]:
    """Estimate in USD what the image model cost for each store this month (UTC).

    The value is None when some replacement used a model without a known price, or did not
    report its tokens, because a partial sum would look like the real cost.
    """
    rows = db.session.execute(
        select(
            ObjectReplacement.store_id,
            ObjectReplacement.image_model,
            func.count(),
            func.count(ObjectReplacement.output_tokens),
            func.coalesce(func.sum(ObjectReplacement.text_input_tokens), 0),
            func.coalesce(func.sum(ObjectReplacement.image_input_tokens), 0),
            func.coalesce(func.sum(ObjectReplacement.output_tokens), 0),
        )
        .where(
            ObjectReplacement.store_id.in_(store_ids),
            ObjectReplacement.created_at >= period_start(MONTH, utc_now()),
        )
        .group_by(ObjectReplacement.store_id, ObjectReplacement.image_model)
    )
    costs: dict[int, float | None] = {store_id: 0.0 for store_id in store_ids}
    for store_id, model, total, reported, *tokens in rows:
        prices = PRICES.get(model)
        if prices is None or reported < total or costs[store_id] is None:
            costs[store_id] = None
            continue
        costs[store_id] += sum(float(n) * price for n, price in zip(tokens, prices)) / 1_000_000
    return costs
