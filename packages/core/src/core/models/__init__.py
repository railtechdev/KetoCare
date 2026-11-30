"""SQLAlchemy-модели KetoCare (раздел 4 ТЗ)."""

from .accounts import (
    AccessCode,
    DoctorPatient,
    FamilyNudge,
    Invitation,
    ParentPatient,
    Patient,
    ReminderDelivery,
    ReminderSettings,
    RevokedSession,
    TelegramAccount,
    TrustedDevice,
    User,
    UserBackupCode,
)
from .ai_audit import AiConversation, AiJob, AiTrace, AuditLog, DoctorSummary, ReportJob
from .announcements import Announcement, AnnouncementDelivery
from .base import Base
from .clinical import (
    AedDrug,
    ClinicalNote,
    ControlVisit,
    IntakeOption,
    MedicalProfile,
    Medication,
    PatientIntake,
    Prescription,
)
from .content import (
    DEFAULT_FOOD_STANDARD_ID,
    CustomDish,
    FoodStandard,
    MenuTemplate,
    MenuTemplateItem,
    Product,
    ProductAlias,
    ProductCategory,
    ProductRevision,
    Recipe,
    RecipeImportDraft,
    RecipeIngredient,
)
from .diary import (
    KetoneLog,
    KetoneMethodDict,
    MealLog,
    MedicationLog,
    Menu,
    MenuItem,
    SeizureLog,
    SeizureType,
    SideEffectLog,
    WeightLog,
)
from .files import Attachment
from .idempotency import IdempotencyKey
from .knowledge import KbArticle, KbArticleVersion, KbChunk
from .marketing import Lead
from .settings import AppSetting

__all__ = [
    "Announcement",
    "AnnouncementDelivery",
    "AppSetting",
    "Attachment",
    "Base",
    "IdempotencyKey",
    # accounts
    "User",
    "Patient",
    "ParentPatient",
    "DoctorPatient",
    "FamilyNudge",
    "Invitation",
    "ReminderDelivery",
    "ReminderSettings",
    "TelegramAccount",
    "RevokedSession",
    "TrustedDevice",
    "UserBackupCode",
    "AccessCode",
    # clinical
    "AedDrug",
    "ControlVisit",
    "IntakeOption",
    "MedicalProfile",
    "PatientIntake",
    "Prescription",
    "Medication",
    "ClinicalNote",
    # content
    "ProductCategory",
    "DEFAULT_FOOD_STANDARD_ID",
    "FoodStandard",
    "Product",
    "ProductRevision",
    "Recipe",
    "MenuTemplate",
    "MenuTemplateItem",
    "RecipeIngredient",
    "RecipeImportDraft",
    "ProductAlias",
    "CustomDish",
    # diary
    "SeizureType",
    "KetoneMethodDict",
    "SeizureLog",
    "KetoneLog",
    "WeightLog",
    "MedicationLog",
    "MealLog",
    "SideEffectLog",
    "Menu",
    "MenuItem",
    # ai/audit
    "AiJob",
    "AiTrace",
    "AiConversation",
    "DoctorSummary",
    "ReportJob",
    "AuditLog",
    # marketing
    "KbArticle",
    "KbArticleVersion",
    "KbChunk",
    "Lead",
]
