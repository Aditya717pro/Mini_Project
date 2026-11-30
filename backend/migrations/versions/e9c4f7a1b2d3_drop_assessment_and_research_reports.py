"""drop researcher assessment and research report tables

Revision ID: e9c4f7a1b2d3
Revises: a3f7c1d9e2b4
Create Date: 2026-11-30 12:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "e9c4f7a1b2d3"
down_revision = "a3f7c1d9e2b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("readiness_reports")
    op.drop_table("quality_reports")
    op.drop_table("representativeness_reports")

    op.drop_index("ix_research_reports_type_created", table_name="research_reports")
    op.drop_index("ix_research_reports_owner_created", table_name="research_reports")
    op.drop_index("ix_research_reports_status", table_name="research_reports")
    op.drop_index("ix_research_reports_generated_dataset_id", table_name="research_reports")
    op.drop_index("ix_research_reports_generation_job_id", table_name="research_reports")
    op.drop_index("ix_research_reports_dataset_version_id", table_name="research_reports")
    op.drop_index("ix_research_reports_dataset_id", table_name="research_reports")
    op.drop_index("ix_research_reports_owner_id", table_name="research_reports")
    op.drop_index("ix_research_reports_report_type", table_name="research_reports")
    op.drop_index("ix_research_reports_report_id", table_name="research_reports")
    op.drop_table("research_reports")


def downgrade() -> None:
    op.create_table(
        "representativeness_reports",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("dataset_id", sa.String(length=36), nullable=False),
        sa.Column("dataset_version_id", sa.String(length=36), nullable=False),
        sa.Column("age_bands_json", sa.JSON(), nullable=False),
        sa.Column("pregnancy_stages_json", sa.JSON(), nullable=False),
        sa.Column("paediatric_groups_json", sa.JSON(), nullable=False),
        sa.Column("geography_json", sa.JSON(), nullable=False),
        sa.Column("missing_attributes_json", sa.JSON(), nullable=False),
        sa.Column("coverage_notes_json", sa.JSON(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_representativeness_reports_dataset_id_datasets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_version_id"],
            ["dataset_versions.id"],
            name=op.f("fk_representativeness_reports_dataset_version_id_dataset_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_representativeness_reports")),
        sa.UniqueConstraint("dataset_version_id", name=op.f("uq_representativeness_reports_dataset_version_id")),
    )
    op.create_table(
        "quality_reports",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("dataset_id", sa.String(length=36), nullable=False),
        sa.Column("dataset_version_id", sa.String(length=36), nullable=False),
        sa.Column("etl_job_id", sa.String(length=36), nullable=True),
        sa.Column("overall_score", sa.Integer(), nullable=False),
        sa.Column("formula_version", sa.String(length=20), nullable=False),
        sa.Column("dimensions_json", sa.JSON(), nullable=False),
        sa.Column("findings_json", sa.JSON(), nullable=False),
        sa.Column("sample_size", sa.Integer(), nullable=False),
        sa.Column("method", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_quality_reports_dataset_id_datasets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_version_id"],
            ["dataset_versions.id"],
            name=op.f("fk_quality_reports_dataset_version_id_dataset_versions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["etl_job_id"],
            ["etl_jobs.id"],
            name=op.f("fk_quality_reports_etl_job_id_etl_jobs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quality_reports")),
        sa.UniqueConstraint("dataset_version_id", "formula_version", name="uq_quality_report_version_formula"),
    )
    op.create_table(
        "readiness_reports",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("dataset_id", sa.String(length=36), nullable=False),
        sa.Column("dataset_version_id", sa.String(length=36), nullable=False),
        sa.Column("quality_report_id", sa.String(length=36), nullable=True),
        sa.Column("research_task", sa.Text(), nullable=False),
        sa.Column("overall_score", sa.Integer(), nullable=False),
        sa.Column("verdict", sa.String(length=40), nullable=False),
        sa.Column("categories_json", sa.JSON(), nullable=False),
        sa.Column("limitations_json", sa.JSON(), nullable=False),
        sa.Column("recommendations_json", sa.JSON(), nullable=False),
        sa.Column("method", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_readiness_reports_dataset_id_datasets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_version_id"],
            ["dataset_versions.id"],
            name=op.f("fk_readiness_reports_dataset_version_id_dataset_versions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["quality_report_id"],
            ["quality_reports.id"],
            name=op.f("fk_readiness_reports_quality_report_id_quality_reports"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_readiness_reports")),
        sa.UniqueConstraint("dataset_version_id", "research_task", name="uq_readiness_report_version_task"),
    )

    op.create_table(
        "research_reports",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("report_id", sa.String(length=64), nullable=False),
        sa.Column("report_type", sa.String(length=48), nullable=False),
        sa.Column("title", sa.String(length=250), nullable=False),
        sa.Column("owner_id", sa.String(length=36), nullable=False),
        sa.Column("dataset_id", sa.String(length=36), nullable=True),
        sa.Column("dataset_version_id", sa.String(length=36), nullable=True),
        sa.Column("experiment_id", sa.String(length=36), nullable=True),
        sa.Column("comparison_id", sa.String(length=36), nullable=True),
        sa.Column("privacy_evaluation_id", sa.String(length=36), nullable=True),
        sa.Column("utility_evaluation_id", sa.String(length=36), nullable=True),
        sa.Column("generation_job_id", sa.String(length=36), nullable=True),
        sa.Column("generated_dataset_id", sa.String(length=36), nullable=True),
        sa.Column("report_file_path", sa.Text(), nullable=False),
        sa.Column("file_checksum", sa.String(length=64), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("template_version", sa.String(length=32), nullable=False),
        sa.Column("report_data_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name="fk_research_reports_owner_id_users", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["experiment_id"],
            ["synthmed_experiments.id"],
            name="fk_research_reports_experiment_id_synthmed_experiments",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["comparison_id"],
            ["synthmed_comparisons.id"],
            name="fk_research_reports_comparison_id_synthmed_comparisons",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["privacy_evaluation_id"],
            ["synthmed_evaluation_reports.id"],
            name="fk_research_reports_privacy_evaluation_id_synthmed_evaluation_reports",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["utility_evaluation_id"],
            ["synthmed_utility_evaluations.id"],
            name="fk_research_reports_utility_evaluation_id_synthmed_utility_evaluations",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_research_reports"),
        sa.UniqueConstraint("report_id", name="uq_research_reports_report_id"),
    )
    op.create_index("ix_research_reports_report_id", "research_reports", ["report_id"], unique=True)
    op.create_index("ix_research_reports_report_type", "research_reports", ["report_type"])
    op.create_index("ix_research_reports_owner_id", "research_reports", ["owner_id"])
    op.create_index("ix_research_reports_dataset_id", "research_reports", ["dataset_id"])
    op.create_index("ix_research_reports_dataset_version_id", "research_reports", ["dataset_version_id"])
    op.create_index("ix_research_reports_generation_job_id", "research_reports", ["generation_job_id"])
    op.create_index("ix_research_reports_generated_dataset_id", "research_reports", ["generated_dataset_id"])
    op.create_index("ix_research_reports_status", "research_reports", ["status"])
    op.create_index("ix_research_reports_owner_created", "research_reports", ["owner_id", "created_at"])
    op.create_index("ix_research_reports_type_created", "research_reports", ["report_type", "created_at"])
