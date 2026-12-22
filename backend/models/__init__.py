"""DB のテーブル(SQLAlchemy のモデル)。DB設計(docs/DB設計.md)のとおりに作る。

Alembic がすべての表を見つけられるように、モデルはここで import する。
"""

from models.app_setting import AppSetting
from models.base import Base
from models.cook_log import CookLog, CookLogItem
from models.family import FamilyMember, MemberDislike
from models.household import Household
from models.master import (
    AgeGroup,
    Category,
    ItemTemplate,
    StockpileGroup,
    StorageLocation,
    Subcategory,
    Unit,
)
from models.meal_plan import (
    MealPlan,
    MealPlanAlternative,
    MealPlanAlternativeMember,
    MealPlanItem,
    MealPlanStockUse,
    MealPlanUnfilledSlot,
)
from models.plan import Plan
from models.recipe import FoodTag, FoodTagGroup, Recipe, RecipeAlternative, RecipeIngredient, RecipeTag
from models.shopping_list import ShoppingList, ShoppingListItem, ShoppingListUnclassifiedStock
from models.stock_item import StockItem
from models.stock_tag import StockItemTag, StockTag
from models.stripe_webhook_event import StripeWebhookEvent
from models.usage import PhotoScan, SuggestionUse, UsageNotice
from models.user import User

__all__ = [
    "AgeGroup",
    "AppSetting",
    "Base",
    "Category",
    "CookLog",
    "CookLogItem",
    "FamilyMember",
    "FoodTag",
    "FoodTagGroup",
    "Household",
    "ItemTemplate",
    "MealPlan",
    "MealPlanAlternative",
    "MealPlanAlternativeMember",
    "MealPlanItem",
    "MealPlanStockUse",
    "MealPlanUnfilledSlot",
    "MemberDislike",
    "PhotoScan",
    "Plan",
    "Recipe",
    "RecipeAlternative",
    "RecipeIngredient",
    "RecipeTag",
    "ShoppingList",
    "ShoppingListItem",
    "ShoppingListUnclassifiedStock",
    "StockItem",
    "StockItemTag",
    "StockTag",
    "StockpileGroup",
    "StorageLocation",
    "StripeWebhookEvent",
    "Subcategory",
    "SuggestionUse",
    "Unit",
    "UsageNotice",
    "User",
]
