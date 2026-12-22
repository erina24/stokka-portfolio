"""Read saved display quantities identically for detail and saved-plan GET.

This does not change the immutable JSON, required material amounts or stock uses.
"""

from schemas.meal_suggestions import AdditionalIngredient
from services.meal_display import MissingUnitMasterError, format_shortage_quantity, load_unit_names


def snapshot_additional_ingredients(db, snapshot):
    if snapshot is None:
        additional_ingredients = None
    else:
        snapshot_unit_codes = {
            item.unit_code
            for item in snapshot.shortages
            if item.calculation_status == "verified"
            and item.missing_quantity is not None
            and item.unit_code is not None
        }
        try:
            snapshot_unit_names = load_unit_names(db, snapshot_unit_codes)
        except MissingUnitMasterError:
            # The saved display text remains usable if its current master entry is absent.
            snapshot_unit_names = None
        additional_ingredients = []
        for index, item in enumerate(snapshot.additional_ingredients):
            quantity_text = item.quantity_text
            if snapshot_unit_names is not None and index < len(snapshot.shortages):
                shortage = snapshot.shortages[index]
                if (
                    shortage.name == item.name
                    and shortage.calculation_status == "verified"
                    and shortage.missing_quantity is not None
                ):
                    quantity_text = format_shortage_quantity(
                        shortage.missing_quantity, shortage.unit_code, snapshot_unit_names
                    )
            additional_ingredients.append(AdditionalIngredient(name=item.name, quantity_text=quantity_text))
    return additional_ingredients
