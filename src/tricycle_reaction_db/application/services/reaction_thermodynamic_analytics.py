"""Visibility-scoped statistics and export for materialized reaction paths."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import AsyncIterator
from typing import Any, cast
from uuid import UUID

from sqlalchemy import and_, false, func, or_, select, true
from sqlalchemy.orm import Session as SASession
from sqlmodel import Session, col

from tricycle_reaction_db.application.dtos import (
    MappedReactionThermodynamicStatistics,
    ThermodynamicDistributionBin,
    ThermodynamicDistributionCategory,
    ThermodynamicScatterPoint,
)
from tricycle_reaction_db.application.services.authorization import ProjectPermission
from tricycle_reaction_db.application.services.mapped_reaction_runtime import profile_levels
from tricycle_reaction_db.application.services.mapped_reaction_thermodynamics import (
    format_composite_level_of_theory,
)
from tricycle_reaction_db.application.services.queries import (
    _enforce_candidate_limit,
    logical_reaction_filter_expression_predicate,
    profile_level_expression,
)
from tricycle_reaction_db.application.services.query_visibility import (
    QueryVisibilityScope,
    mapped_reaction_id_is_visible,
    needs_profile_source_checks,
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
    include_unknown: bool = True,
    profile_level: str | None = None,
    filter_expression: str | None = None,
    has_activation_gibbs_free_energy: bool | None = None,
    has_reaction_gibbs_free_energy: bool | None = None,
) -> Any:
    profile = MappedReactionThermodynamicProfile
    mapped_visibility = mapped_reaction_id_is_visible(scope, col(MappedReaction.id))
    profile_visibility = thermodynamic_profile_is_visible(
        scope, profile, mapped_reaction_id=col(MappedReaction.id), include_unknown=include_unknown
    )
    if (
        profile_level is None
        and filter_expression is None
        and not has_activation_gibbs_free_energy
        and not has_reaction_gibbs_free_energy
    ):
        return and_(mapped_visibility, profile_visibility)

    predicates: list[Any] = [mapped_visibility, profile_visibility]
    if profile_level is not None:
        predicates.append(profile_level_expression() == profile_level)
    structure_predicates: list[Any] = []
    if filter_expression is not None:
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


def _statistics_statement(predicate: Any, bin_count: int) -> Any:
    """Filter source evidence once and build all charts from the same snapshot."""
    profile = MappedReactionThermodynamicProfile
    visible = (
        select(
            col(profile.id),
            col(profile.mapped_reaction_id),
            col(profile.activation_gibbs_free_energy_kcal_mol).label("activation"),
            col(profile.reaction_gibbs_free_energy_kcal_mol).label("reaction"),
            col(profile.electronic_level),
            col(profile.thermochemistry_level),
            col(profile.temperature_kelvin),
        )
        .select_from(profile)
        .join(MappedReaction, col(MappedReaction.id) == col(profile.mapped_reaction_id))
        .where(predicate)
        .cte("visible_profiles")
        .prefix_with("MATERIALIZED")
    )
    v = visible.c
    totals = select(
        func.count(func.distinct(v.mapped_reaction_id)).label("mapped_count"),
        func.count().label("profile_count"),
        func.count(v.activation).label("activation_count"),
        func.count(v.reaction).label("reaction_count"),
        func.count(v.activation).filter(v.reaction.is_not(None)).label("complete_count"),
        func.min(v.activation).label("activation_min"),
        func.max(v.activation).label("activation_max"),
        func.min(v.reaction).label("reaction_min"),
        func.max(v.reaction).label("reaction_max"),
    ).cte("totals")

    def chart(statement: Any) -> Any:
        # Return only grouped buckets/categories and the bounded scatter sample.
        rows = statement.subquery()
        return select(func.json_agg(func.json_build_array(*rows.c))).scalar_subquery()

    def histogram(column: Any, low: Any, high: Any) -> Any:
        # width_bucket rejects equal endpoints. A constant series has one bin.
        bucket = func.coalesce(func.width_bucket(column, low, func.nullif(high, low), bin_count), 1)
        return chart(
            select(bucket, func.count())
            .select_from(visible.join(totals, true()))
            .where(column.is_not(None))
            .group_by(bucket)
        )

    levels = select(v.electronic_level, v.thermochemistry_level, func.count()).group_by(
        v.electronic_level, v.thermochemistry_level
    )
    temperatures = (
        select(v.temperature_kelvin, func.count())
        .group_by(v.temperature_kelvin)
        .order_by(v.temperature_kelvin)
    )
    scatter = (
        select(
            v.mapped_reaction_id,
            col(MappedReaction.mapped_reaction_smiles),
            col(MappedReaction.project_id),
            v.activation,
            v.reaction,
        )
        .select_from(visible)
        .join(MappedReaction, col(MappedReaction.id) == v.mapped_reaction_id)
        .where(v.activation.is_not(None), v.reaction.is_not(None))
        .order_by(v.mapped_reaction_id, v.id)
        .limit(get_settings().runtime.analytics_max_scatter_points)
    )
    return select(
        totals,
        histogram(v.activation, totals.c.activation_min, totals.c.activation_max),
        histogram(v.reaction, totals.c.reaction_min, totals.c.reaction_max),
        chart(levels),
        chart(temperatures),
        chart(scatter),
    )


def _histogram(
    rows: list[tuple[int, int]], minimum: float | None, maximum: float | None, bin_count: int
) -> list[ThermodynamicDistributionBin]:
    if minimum is None or maximum is None:
        return []
    if minimum == maximum:
        return [
            ThermodynamicDistributionBin(
                lower=minimum, upper=maximum, count=sum(count for _, count in rows)
            )
        ]
    width = (maximum - minimum) / bin_count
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
    async def available_levels(scope: QueryVisibilityScope) -> list[str]:
        """List distinct display levels without fetching charts or exposing hidden profiles."""
        profile = MappedReactionThermodynamicProfile
        async with session_factory() as session:
            include_unknown = (
                not scope.uses_project_owned_fast_path
                or await needs_profile_source_checks(
                    session, scope.owns(col(MappedReaction.project_id))
                )
            )
            predicate = await _profile_predicate(session, scope, include_unknown=include_unknown)
            rows = await session.execute(
                select(col(profile.electronic_level), col(profile.thermochemistry_level))
                .select_from(profile)
                .join(MappedReaction, col(MappedReaction.id) == col(profile.mapped_reaction_id))
                .where(predicate)
                .distinct()
            )
            return sorted({_level_label(electronic, thermal) for electronic, thermal in rows})

    @staticmethod
    async def statistics(
        project_id: UUID,
        *,
        profile_level: str | None = None,
        filter_expression: str | None = None,
        has_activation_gibbs_free_energy: bool | None = None,
        has_reaction_gibbs_free_energy: bool | None = None,
    ) -> MappedReactionThermodynamicStatistics:
        scope = await query_visibility_scope(project_id=project_id)
        return await ReactionThermodynamicAnalyticsService.scoped_statistics(
            [scope],
            profile_level=profile_level,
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
        profile_level: str | None = None,
        filter_expression: str | None = None,
        has_activation_gibbs_free_energy: bool | None = None,
        has_reaction_gibbs_free_energy: bool | None = None,
    ) -> MappedReactionThermodynamicStatistics:
        bin_count = get_settings().runtime.analytics_histogram_bin_count
        async with session_factory() as session:
            owners = [
                scope.owns(col(MappedReaction.project_id))
                for scope in scopes
                if scope.uses_project_owned_fast_path
            ]
            include_unknown = bool(owners) and await needs_profile_source_checks(
                session, or_(*owners)
            )
            predicates = [
                await _profile_predicate(
                    session,
                    scope,
                    include_unknown=include_unknown,
                    profile_level=profile_level,
                    filter_expression=filter_expression,
                    has_activation_gibbs_free_energy=has_activation_gibbs_free_energy,
                    has_reaction_gibbs_free_energy=has_reaction_gibbs_free_energy,
                )
                for scope in scopes
            ]
            predicate = or_(false(), *predicates)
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
                activation_rows,
                reaction_rows,
                level_rows,
                temperature_rows,
                scatter_rows,
            ) = (await session.execute(_statistics_statement(predicate, bin_count))).one()

        level_counts: dict[str, int] = {}
        for electronic, thermal, count in level_rows or []:
            label = _level_label(electronic, thermal)
            level_counts[label] = level_counts.get(label, 0) + int(count)
        return MappedReactionThermodynamicStatistics(
            mapped_reaction_count=mapped_count,
            profile_count=profile_count,
            activation_profile_count=activation_count,
            reaction_profile_count=reaction_count,
            complete_profile_count=complete_count,
            activation_gibbs_free_energy_kcal_mol=_histogram(
                activation_rows or [], activation_min, activation_max, bin_count
            ),
            reaction_gibbs_free_energy_kcal_mol=_histogram(
                reaction_rows or [], reaction_min, reaction_max, bin_count
            ),
            level_of_theory=sorted(
                [
                    ThermodynamicDistributionCategory(label=label, count=count)
                    for label, count in level_counts.items()
                ],
                key=lambda item: (-item.count, item.label),
            ),
            temperature_kelvin=[
                ThermodynamicDistributionCategory(
                    label=f"{float(temperature):g} K", count=int(count)
                )
                for temperature, count in temperature_rows or []
            ],
            scatter=[
                ThermodynamicScatterPoint(
                    mapped_reaction_id=mapped_id,
                    mapped_reaction_smiles=smiles,
                    project_id=owner,
                    activation_gibbs_free_energy_kcal_mol=float(activation),
                    reaction_gibbs_free_energy_kcal_mol=float(reaction),
                )
                for mapped_id, smiles, owner, activation, reaction in scatter_rows or []
            ],
        )

    @staticmethod
    async def export_csv(
        project_id: UUID,
        *,
        profile_level: str | None = None,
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
                profile_level=profile_level,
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
