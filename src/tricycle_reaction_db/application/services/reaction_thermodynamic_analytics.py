"""Visibility-scoped statistics and export for materialized reaction paths."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import AsyncIterator
from typing import Any, cast
from uuid import UUID

from sqlalchemy import and_, false, func, or_, select
from sqlalchemy.orm import Session as SASession
from sqlmodel import Session, col

from tricycle_reaction_db.application.dtos import (
    MappedReactionThermodynamicStatistics,
    ThermodynamicDistributionBin,
    ThermodynamicDistributionCategory,
    ThermodynamicScatterPoint,
)
from tricycle_reaction_db.application.services.authorization import ProjectPermission
from tricycle_reaction_db.application.services.da_reaction_center import da_center_predicate
from tricycle_reaction_db.application.services.mapped_reaction_runtime import profile_levels
from tricycle_reaction_db.application.services.mapped_reaction_thermodynamics import (
    format_composite_level_of_theory,
)
from tricycle_reaction_db.application.services.queries import (
    _enforce_candidate_limit,
    logical_reaction_filter_expression_predicate,
)
from tricycle_reaction_db.application.services.query_visibility import (
    QueryVisibilityScope,
    mapped_reaction_id_is_visible,
    query_visibility_scope,
    thermodynamic_profile_is_visible,
)
from tricycle_reaction_db.application.services.reaction_cpu_time_export import (
    CPU_TIME_COLUMNS,
    SUBSTRATE_TIME_COLUMNS,
    ProfileCostKey,
    ReactionCpuTimeExport,
)
from tricycle_reaction_db.core.config import get_settings
from tricycle_reaction_db.db.models import (
    MappedReaction,
    MappedReactionThermodynamicProfile,
)
from tricycle_reaction_db.db.session import session_factory

_PROFILE_COLUMNS = (
    "mapped_reaction_id",
    "logical_reaction_id",
    "mapped_reaction_key",
    "mapped_reaction_kind",
    "mapped_reaction_smiles",
    "mapping_hash",
    "policy_version",
    "electronic_level",
    "thermochemistry_level",
    "level_of_theory",
    "temperature_kelvin",
    "pressure_atm",
    *CPU_TIME_COLUMNS,
    *SUBSTRATE_TIME_COLUMNS,
    "activation_enthalpy_kcal_mol",
    "activation_gibbs_free_energy_kcal_mol",
    "reaction_enthalpy_kcal_mol",
    "reaction_gibbs_free_energy_kcal_mol",
    "mapped_reaction_url",
)


async def _profile_predicate(
    session: Any,
    scope: Any,
    *,
    da_reaction_center: bool = False,
    filter_expression: str | None = None,
    has_activation_gibbs_free_energy: bool | None = None,
    has_reaction_gibbs_free_energy: bool | None = None,
) -> Any:
    profile = MappedReactionThermodynamicProfile
    mapped_visibility = mapped_reaction_id_is_visible(scope, col(MappedReaction.id))
    profile_visibility = thermodynamic_profile_is_visible(
        scope, profile, mapped_reaction_id=col(MappedReaction.id)
    )
    if (
        filter_expression is None
        and not da_reaction_center
        and not has_activation_gibbs_free_energy
        and not has_reaction_gibbs_free_energy
    ):
        return and_(mapped_visibility, profile_visibility)

    predicates: list[Any] = [mapped_visibility, profile_visibility]
    structure_predicates: list[Any] = []
    center_only = False
    if filter_expression is not None:
        if len(filter_expression) > get_settings().runtime.structure_query_max_characters:
            raise ValueError("filter_expression exceeds the configured character budget")
        try:
            expression = json.loads(filter_expression)
        except ValueError as exc:
            raise ValueError("filter_expression must contain valid JSON") from exc
        center_only = (
            isinstance(expression, dict)
            and set(expression) == {"field", "value"}
            and expression["field"] == "da_reaction_center"
            and expression["value"] is True
        )
    if center_only or da_reaction_center:
        predicates.append(await da_center_predicate(session, mapped_visibility))
    if filter_expression is not None and not center_only:
        predicates.append(
            logical_reaction_filter_expression_predicate(
                filter_expression,
                scope,
                structure_predicates,
                mapped_profile=True,
            )
        )
    for structure_predicate in structure_predicates:
        await _enforce_candidate_limit(
            select(col(MappedReaction.id)).where(
                mapped_visibility,
                structure_predicate,
            ),
            label="reaction structure query",
            session=session,
        )

    if has_activation_gibbs_free_energy:
        predicates.append(col(profile.activation_gibbs_free_energy_kcal_mol).is_not(None))
    if has_reaction_gibbs_free_energy:
        predicates.append(col(profile.reaction_gibbs_free_energy_kcal_mol).is_not(None))
    return and_(*predicates)


def _level_label(electronic_level: list[Any], thermochemistry_level: list[Any]) -> str:
    return format_composite_level_of_theory(electronic_level, thermochemistry_level)


async def _histogram(
    session: Any,
    *,
    column: Any,
    minimum: float | None,
    maximum: float | None,
    predicate: Any,
) -> list[ThermodynamicDistributionBin]:
    if minimum is None or maximum is None:
        return []
    if minimum == maximum:
        count = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(MappedReactionThermodynamicProfile)
                    .join(
                        MappedReaction,
                        col(MappedReaction.id)
                        == col(MappedReactionThermodynamicProfile.mapped_reaction_id),
                    )
                    .where(predicate, column == minimum)
                )
            ).scalar_one()
        )
        return [
            ThermodynamicDistributionBin(lower=float(minimum), upper=float(maximum), count=count)
        ]

    bin_count = get_settings().runtime.analytics_histogram_bin_count
    width = (maximum - minimum) / bin_count
    bucket = func.width_bucket(column, minimum, maximum, bin_count)
    rows = (
        await session.execute(
            select(bucket, func.count())
            .select_from(MappedReactionThermodynamicProfile)
            .join(
                MappedReaction,
                col(MappedReaction.id)
                == col(MappedReactionThermodynamicProfile.mapped_reaction_id),
            )
            .where(predicate, column.is_not(None))
            .group_by(bucket)
        )
    ).all()
    counts = [0] * bin_count
    for raw_bucket, raw_count in rows:
        index = min(max(int(raw_bucket) - 1, 0), bin_count - 1)
        counts[index] += int(raw_count)
    return [
        ThermodynamicDistributionBin(
            lower=round(float(minimum + width * index), 6),
            upper=round(
                float(maximum if index == bin_count - 1 else minimum + width * (index + 1)),
                6,
            ),
            count=count,
        )
        for index, count in enumerate(counts)
    ]


class ReactionThermodynamicAnalyticsService:
    """Build read-only aggregates without bypassing artifact-rooted visibility."""

    @staticmethod
    async def statistics(
        project_id: UUID,
        *,
        da_reaction_center: bool = False,
        filter_expression: str | None = None,
        has_activation_gibbs_free_energy: bool | None = None,
        has_reaction_gibbs_free_energy: bool | None = None,
    ) -> MappedReactionThermodynamicStatistics:
        scope = await query_visibility_scope(project_id=project_id)
        return await ReactionThermodynamicAnalyticsService.scoped_statistics(
            [scope],
            da_reaction_center=da_reaction_center,
            filter_expression=filter_expression,
            has_activation_gibbs_free_energy=has_activation_gibbs_free_energy,
            has_reaction_gibbs_free_energy=has_reaction_gibbs_free_energy,
        )

    @staticmethod
    def csv_header() -> str:
        return ",".join(_PROFILE_COLUMNS) + "\n"

    @staticmethod
    async def scoped_statistics(
        scopes: list[QueryVisibilityScope],
        *,
        da_reaction_center: bool = False,
        filter_expression: str | None = None,
        has_activation_gibbs_free_energy: bool | None = None,
        has_reaction_gibbs_free_energy: bool | None = None,
    ) -> MappedReactionThermodynamicStatistics:
        profile = MappedReactionThermodynamicProfile
        async with session_factory() as session:
            predicates = [
                await _profile_predicate(
                    session,
                    scope,
                    da_reaction_center=da_reaction_center,
                    filter_expression=filter_expression,
                    has_activation_gibbs_free_energy=has_activation_gibbs_free_energy,
                    has_reaction_gibbs_free_energy=has_reaction_gibbs_free_energy,
                )
                for scope in scopes
            ]
            predicate = or_(false(), *predicates)
            activation = col(profile.activation_gibbs_free_energy_kcal_mol)
            reaction = col(profile.reaction_gibbs_free_energy_kcal_mol)
            (
                mapped_count,
                profile_count,
                activation_count,
                reaction_count,
                complete_count,
                activation_min,
                activation_max,
                reaction_min,
                reaction_max,
            ) = (
                await session.execute(
                    select(
                        func.count(func.distinct(col(profile.mapped_reaction_id))),
                        func.count(),
                        func.count(activation),
                        func.count(reaction),
                        func.count(activation).filter(reaction.is_not(None)),
                        func.min(activation),
                        func.max(activation),
                        func.min(reaction),
                        func.max(reaction),
                    )
                    .select_from(profile)
                    .join(MappedReaction, col(MappedReaction.id) == col(profile.mapped_reaction_id))
                    .where(predicate)
                )
            ).one()
            activation_histogram = await _histogram(
                session,
                column=col(profile.activation_gibbs_free_energy_kcal_mol),
                minimum=float(activation_min) if activation_min is not None else None,
                maximum=float(activation_max) if activation_max is not None else None,
                predicate=predicate,
            )
            reaction_histogram = await _histogram(
                session,
                column=col(profile.reaction_gibbs_free_energy_kcal_mol),
                minimum=float(reaction_min) if reaction_min is not None else None,
                maximum=float(reaction_max) if reaction_max is not None else None,
                predicate=predicate,
            )
            level_rows = (
                await session.execute(
                    select(
                        col(profile.electronic_level),
                        col(profile.thermochemistry_level),
                        func.count(),
                    )
                    .select_from(profile)
                    .join(MappedReaction, col(MappedReaction.id) == col(profile.mapped_reaction_id))
                    .where(predicate)
                    .group_by(col(profile.electronic_level), col(profile.thermochemistry_level))
                )
            ).all()
            temperature_rows = (
                await session.execute(
                    select(col(profile.temperature_kelvin), func.count())
                    .select_from(profile)
                    .join(MappedReaction, col(MappedReaction.id) == col(profile.mapped_reaction_id))
                    .where(predicate)
                    .group_by(col(profile.temperature_kelvin))
                    .order_by(col(profile.temperature_kelvin))
                )
            ).all()
            scatter_rows = (
                await session.execute(
                    select(
                        col(MappedReaction.id),
                        col(MappedReaction.mapped_reaction_smiles),
                        col(MappedReaction.project_id),
                        col(profile.activation_gibbs_free_energy_kcal_mol),
                        col(profile.reaction_gibbs_free_energy_kcal_mol),
                    )
                    .select_from(profile)
                    .join(MappedReaction, col(MappedReaction.id) == col(profile.mapped_reaction_id))
                    .where(
                        predicate,
                        col(profile.activation_gibbs_free_energy_kcal_mol).is_not(None),
                        col(profile.reaction_gibbs_free_energy_kcal_mol).is_not(None),
                    )
                    .order_by(col(MappedReaction.id), col(profile.id))
                    .limit(get_settings().runtime.analytics_max_scatter_points)
                )
            ).all()

        return MappedReactionThermodynamicStatistics(
            mapped_reaction_count=mapped_count,
            profile_count=profile_count,
            activation_profile_count=activation_count,
            reaction_profile_count=reaction_count,
            complete_profile_count=complete_count,
            activation_gibbs_free_energy_kcal_mol=activation_histogram,
            reaction_gibbs_free_energy_kcal_mol=reaction_histogram,
            level_of_theory=sorted(
                [
                    ThermodynamicDistributionCategory(
                        label=_level_label(list(electronic), list(thermochemistry)),
                        count=int(count),
                    )
                    for electronic, thermochemistry, count in level_rows
                ],
                key=lambda item: (-item.count, item.label),
            ),
            temperature_kelvin=[
                ThermodynamicDistributionCategory(
                    label=f"{float(temperature):g} K", count=int(count)
                )
                for temperature, count in temperature_rows
            ],
            scatter=[
                ThermodynamicScatterPoint(
                    mapped_reaction_id=mapped_id,
                    mapped_reaction_smiles=smiles,
                    project_id=owner,
                    activation_gibbs_free_energy_kcal_mol=float(activation),
                    reaction_gibbs_free_energy_kcal_mol=float(reaction),
                )
                for mapped_id, smiles, owner, activation, reaction in scatter_rows
            ],
        )

    @staticmethod
    async def export_csv(
        project_id: UUID,
        *,
        da_reaction_center: bool = False,
        filter_expression: str | None = None,
        has_activation_gibbs_free_energy: bool | None = None,
        has_reaction_gibbs_free_energy: bool | None = None,
        limit: int | None = None,
        offset: int = 0,
        frontend_base_url: str | None = None,
    ) -> AsyncIterator[str]:
        """Capture request visibility before response body streaming begins."""

        if limit is not None and limit < 1:
            raise ValueError("limit must be positive")
        if offset < 0:
            raise ValueError("offset must be non-negative")
        scope = await query_visibility_scope(
            permission=ProjectPermission.ARTIFACT_DOWNLOAD, project_id=project_id
        )
        async with session_factory() as session:
            predicate = await _profile_predicate(
                session,
                scope,
                da_reaction_center=da_reaction_center,
                filter_expression=filter_expression,
                has_activation_gibbs_free_energy=has_activation_gibbs_free_energy,
                has_reaction_gibbs_free_energy=has_reaction_gibbs_free_energy,
            )
        return ReactionThermodynamicAnalyticsService._export_csv_rows(
            predicate,
            visible_mappings=mapped_reaction_id_is_visible(scope, col(MappedReaction.id)),
            project_id=project_id,
            frontend_base_url=frontend_base_url or get_settings().identity.oidc_frontend_url,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    async def _export_csv_rows(
        predicate: Any,
        *,
        visible_mappings: Any,
        project_id: UUID,
        frontend_base_url: str,
        limit: int | None = None,
        offset: int = 0,
    ) -> AsyncIterator[str]:
        """Stream one CSV row for every visible materialized profile."""

        profile = MappedReactionThermodynamicProfile
        statement = (
            select(
                col(MappedReaction.id),
                col(MappedReaction.logical_reaction_id),
                col(MappedReaction.mapped_reaction_key),
                col(MappedReaction.mapped_reaction_kind),
                col(MappedReaction.mapped_reaction_smiles),
                col(MappedReaction.mapping_hash),
                col(profile.policy_version),
                col(profile.electronic_level),
                col(profile.thermochemistry_level),
                col(profile.temperature_kelvin),
                col(profile.pressure_atm),
                col(profile.activation_enthalpy_kcal_mol),
                col(profile.activation_gibbs_free_energy_kcal_mol),
                col(profile.reaction_enthalpy_kcal_mol),
                col(profile.reaction_gibbs_free_energy_kcal_mol),
            )
            .select_from(profile)
            .join(MappedReaction, col(MappedReaction.id) == col(profile.mapped_reaction_id))
            .where(predicate)
            .order_by(col(MappedReaction.id), col(profile.id))
        )
        if limit is not None:
            statement = statement.limit(limit)
        if offset:
            statement = statement.offset(offset)

        def encode(values: list[Any]) -> str:
            buffer = io.StringIO(newline="")
            csv.writer(buffer, lineterminator="\n").writerow(values)
            return buffer.getvalue()

        yield encode(list(_PROFILE_COLUMNS))
        async with session_factory() as session:
            result = await session.stream(statement)
            costs: ReactionCpuTimeExport | None = None
            async for partition in result.partitions(128):
                if costs is None:
                    costs = await session.run_sync(
                        lambda sync_session: ReactionCpuTimeExport(
                            cast(Session, sync_session), project_id, visible_mappings
                        )
                    )
                profile_keys = [(row[0], profile_levels(row[7], row[8])) for row in partition]
                cost_cache = costs
                assert cost_cache is not None

                def load_partition_costs(
                    sync_session: SASession,
                    cache: ReactionCpuTimeExport = cost_cache,
                    keys: list[ProfileCostKey] = profile_keys,
                ) -> dict[ProfileCostKey, dict[str, Any]]:
                    return cache.load(cast(Session, sync_session), keys)

                times = await session.run_sync(load_partition_costs)
                for row, key in zip(partition, profile_keys, strict=True):
                    (
                        mapped_id,
                        logical_id,
                        mapped_key,
                        mapped_kind,
                        mapped_smiles,
                        mapping_hash,
                        policy_version,
                        electronic_level,
                        thermochemistry_level,
                        temperature,
                        pressure,
                        activation_enthalpy,
                        activation_gibbs,
                        reaction_enthalpy,
                        reaction_gibbs,
                    ) = row
                    yield encode(
                        [
                            mapped_id,
                            logical_id,
                            mapped_key,
                            getattr(mapped_kind, "value", mapped_kind),
                            mapped_smiles,
                            mapping_hash,
                            policy_version,
                            json.dumps(electronic_level, ensure_ascii=True, separators=(",", ":")),
                            json.dumps(
                                thermochemistry_level, ensure_ascii=True, separators=(",", ":")
                            ),
                            _level_label(list(electronic_level), list(thermochemistry_level)),
                            temperature,
                            pressure,
                            *(times[key][column] for column in CPU_TIME_COLUMNS),
                            *(times[key][column] for column in SUBSTRATE_TIME_COLUMNS),
                            activation_enthalpy,
                            activation_gibbs,
                            reaction_enthalpy,
                            reaction_gibbs,
                            f"{frontend_base_url.rstrip('/')}/mapped-reactions/{mapped_id}"
                            f"?project_id={project_id}",
                        ]
                    )


__all__ = ["ReactionThermodynamicAnalyticsService"]
