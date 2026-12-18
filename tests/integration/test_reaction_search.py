import asyncio
import hashlib
import json
import os
from uuid import uuid4

import pytest
from rdkit import Chem
from sqlalchemy import create_engine, text
from sqlmodel import Session

from tests.config_helpers import copied_application_settings
from tricycle_reaction_db.application.query_cost import QueryBudgetExceeded
from tricycle_reaction_db.application.services import (
    LogicalReactionQueryService,
    MappedReactionQueryService,
)
from tricycle_reaction_db.application.services import queries as query_services
from tricycle_reaction_db.core.config import get_settings
from tricycle_reaction_db.db.models import LogicalReaction, MappedReaction
from tricycle_reaction_db.domain.enums import MappedReactionKind, ReactionClass
from tricycle_reaction_db.domain.identity import SYSTEM_PROJECT_ID

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("TRICYCLE_RUN_DATABASE_TESTS") != "1",
        reason="set TRICYCLE_RUN_DATABASE_TESTS=1 to run database tests",
    ),
]


def _hash(label: str) -> str:
    return hashlib.sha256(f"{label}-{uuid4()}".encode()).hexdigest()


def test_reaction_smarts_and_similarity_use_indexed_rdkit_projections(
    monkeypatch: pytest.MonkeyPatch,
    development_query_principal: object,
) -> None:
    engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    logical_ids = []
    logical_hashes = []
    mapped_hashes = []
    query_smiles = "[C:1]=[C:2]>>[C:1]-[C:2]"
    rare_smiles = "[Ra+2:1]>>[Ra+2:1]"
    try:
        with Session(engine, expire_on_commit=False) as session:
            for index, reaction_smiles in enumerate(
                (
                    query_smiles,
                    query_smiles,
                    "[H:1][H:2]>>[H:1][H:2]",
                    rare_smiles,
                )
            ):
                logical_hash = _hash(f"logical-{index}")
                logical = LogicalReaction(
                    project_id=SYSTEM_PROJECT_ID,
                    reaction_key=f"reaction-search-{uuid4()}",
                    reaction_class=ReactionClass.CYCLOADDITION,
                    reaction_hash=logical_hash,
                )
                session.add(logical)
                session.flush()
                assert logical.id is not None
                mapped = MappedReaction(
                    project_id=SYSTEM_PROJECT_ID,
                    logical_reaction_id=logical.id,
                    mapped_reaction_key=f"path-{index}",
                    mapped_reaction_kind=MappedReactionKind.OTHER,
                    mapped_reaction_smiles=reaction_smiles,
                    mapping_hash=_hash(f"mapped-{index}"),
                )
                session.add(mapped)
                session.flush()
                logical_ids.append(logical.id)
                logical_hashes.append(logical_hash)
                mapped_hashes.append(mapped.mapping_hash)
            # One logical reaction can have several concrete mapped paths.  A
            # logical-path structure query must match either mapped row and
            # return the logical reaction only once.
            session.add(
                MappedReaction(
                    project_id=SYSTEM_PROJECT_ID,
                    logical_reaction_id=logical_ids[0],
                    mapped_reaction_key="path-0-alternate",
                    mapped_reaction_kind=MappedReactionKind.OTHER,
                    mapped_reaction_smiles="[C:1]#[C:2]>>[C:1]-[C:2]",
                    mapping_hash=_hash("mapped-alternate"),
                )
            )
            session.commit()

        smarts = asyncio.run(
            MappedReactionQueryService.list_mapped_reactions(
                project_id=SYSTEM_PROJECT_ID,
                reaction_smarts=query_smiles,
                mapping_hash=mapped_hashes[0],
                limit=20,
                offset=0,
            )
        )
        assert any(
            item.mapped_reaction_smiles == query_smiles and item.reaction_smarts_match
            for item in smarts.items
        )

        reactant = Chem.MolFromSmiles("C=C")
        product = Chem.MolFromSmiles("CC")
        assert reactant is not None and product is not None
        logical_structure = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                reaction_hash=logical_hashes[0],
                reactant_mol_block=Chem.MolToMolBlock(reactant),
                product_mol_block=Chem.MolToMolBlock(product),
                limit=20,
                offset=0,
            )
        )
        assert [item.id for item in logical_structure.items] == [logical_ids[0]]

        logical_mapped_structure = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                reaction_hash=logical_hashes[0],
                reaction_smarts=query_smiles,
                limit=20,
                offset=0,
            )
        )
        assert [item.id for item in logical_mapped_structure.items] == [logical_ids[0]]
        assert logical_mapped_structure.items[0].mapped_reaction_count == 2

        logical_mapped_similarity = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                reaction_hash=logical_hashes[0],
                similarity_reaction_smiles=query_smiles,
                limit=20,
                offset=0,
            )
        )
        assert [item.id for item in logical_mapped_similarity.items] == [logical_ids[0]]
        assert logical_mapped_similarity.items[0].similarity_score == pytest.approx(1.0)

        sorted_matches = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                similarity_reaction_smiles=query_smiles,
                sort_by="reaction_key",
                sort_direction="desc",
                include_totals=False,
                limit=20,
                offset=0,
            )
        )
        keys = [item.reaction_key for item in sorted_matches.items]
        assert len(keys) >= 2
        assert keys == sorted(keys, reverse=True)
        assert all(item.similarity_score is not None for item in sorted_matches.items)

        logical_and = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                filter_expression=json.dumps(
                    {
                        "operator": "and",
                        "conditions": [
                            {"field": "reaction_hash", "value": logical_hashes[0]},
                            {"field": "reaction_class", "value": "cycloaddition"},
                        ],
                    }
                ),
                limit=20,
                offset=0,
            )
        )
        assert [item.id for item in logical_and.items] == [logical_ids[0]]

        logical_or = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                filter_expression=json.dumps(
                    {
                        "operator": "or",
                        "conditions": [
                            {"field": "reaction_hash", "value": logical_hashes[0]},
                            {"field": "reaction_hash", "value": logical_hashes[1]},
                        ],
                    }
                ),
                limit=20,
                offset=0,
            )
        )
        assert {item.id for item in logical_or.items} == {logical_ids[0], logical_ids[1]}

        logical_not = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                filter_expression=json.dumps(
                    {
                        "operator": "and",
                        "conditions": [
                            {"field": "reaction_class", "value": "cycloaddition"},
                            {
                                "field": "reaction_hash",
                                "value": logical_hashes[0],
                                "negated": True,
                            },
                        ],
                    }
                ),
                limit=200,
                offset=0,
            )
        )
        assert logical_ids[0] not in {item.id for item in logical_not.items}
        assert logical_ids[1] in {item.id for item in logical_not.items}

        reactant_only = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                reactant_mol_block=Chem.MolToMolBlock(reactant),
                limit=200,
                offset=0,
            )
        )
        assert {item.id for item in reactant_only.items} >= {logical_ids[0], logical_ids[1]}

        product_only = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                product_mol_block=Chem.MolToMolBlock(product),
                limit=200,
                offset=0,
            )
        )
        assert {item.id for item in product_only.items} >= {logical_ids[0], logical_ids[1]}

        similar = asyncio.run(
            MappedReactionQueryService.list_mapped_reactions(
                project_id=SYSTEM_PROJECT_ID,
                similarity_reaction_smiles=query_smiles,
                minimum_similarity=0.999,
                limit=20,
                offset=0,
            )
        )
        exact = next(item for item in similar.items if item.mapped_reaction_smiles == query_smiles)
        assert exact.similarity_score == pytest.approx(1.0)
        assert exact.reaction_structural_bfp_schema_version == "reaction-structural-bfp-r5-v1"

        settings = copied_application_settings(
            get_settings(), runtime={"structure_candidate_limit": 1}
        )
        monkeypatch.setattr(query_services, "get_settings", lambda: settings)
        with pytest.raises(QueryBudgetExceeded, match="candidate set exceeds the 1-row limit"):
            asyncio.run(
                MappedReactionQueryService.list_mapped_reactions(
                    project_id=SYSTEM_PROJECT_ID,
                    reaction_smarts=query_smiles,
                    limit=1,
                    offset=0,
                )
            )

        indexed_smarts = asyncio.run(
            MappedReactionQueryService.list_mapped_reactions(
                project_id=SYSTEM_PROJECT_ID,
                reaction_smarts=rare_smiles,
                limit=1,
                offset=0,
            )
        )
        assert [item.mapped_reaction_smiles for item in indexed_smarts.items] == [rare_smiles]

        indexed_threshold = asyncio.run(
            MappedReactionQueryService.list_mapped_reactions(
                project_id=SYSTEM_PROJECT_ID,
                similarity_reaction_smiles=rare_smiles,
                minimum_similarity=1.0,
                limit=1,
                offset=0,
            )
        )
        assert [item.mapped_reaction_smiles for item in indexed_threshold.items] == [rare_smiles]

        nearest = asyncio.run(
            MappedReactionQueryService.list_mapped_reactions(
                project_id=SYSTEM_PROJECT_ID,
                similarity_reaction_smiles=rare_smiles,
                limit=1,
                offset=0,
            )
        )
        assert [item.mapped_reaction_smiles for item in nearest.items] == [rare_smiles]

        with engine.begin() as connection:
            connection.execute(text("SET LOCAL enable_seqscan = off"))
            smarts_plan = "\n".join(
                row[0]
                for row in connection.execute(
                    text(
                        "EXPLAIN (COSTS OFF) SELECT id FROM mapped_reaction "
                        "WHERE reaction @> reaction_from_smarts(CAST(:query AS cstring))"
                    ),
                    {"query": query_smiles},
                )
            )
            similarity_plan = "\n".join(
                row[0]
                for row in connection.execute(
                    text(
                        "EXPLAIN (COSTS OFF) SELECT id FROM mapped_reaction ORDER BY "
                        "reaction_structural_bfp <%> reaction_structural_bfp("
                        "reaction_from_smiles(CAST(:query AS cstring)), 5) LIMIT 20"
                    ),
                    {"query": query_smiles},
                )
            )
        assert "ix_mapped_reaction_reaction_gist" in smarts_plan
        assert "ix_mapped_reaction_structural_bfp_gist" in similarity_plan
    finally:
        with Session(engine) as session:
            for logical_id in logical_ids:
                saved = session.get(LogicalReaction, logical_id)
                if saved is not None:
                    session.delete(saved)
            session.commit()
        engine.dispose()
