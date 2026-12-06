import strawberry
from strawberry.asgi import GraphQL
from .database import get_all_files, get_duplicate_groups
from typing import List, Optional

@strawberry.type
class FileType:
    id: str
    name: str
    size: int
    mime_type: str
    modified_time: str
    owned_by_me: bool
    shared: bool


@strawberry.type
class DuplicateGroup:
    name: str
    size: int
    copies: int
    ids: List[str]


@strawberry.type
class Query:
    @strawberry.field
    def all_files(self) -> List[FileType]:
        files = get_all_files()
        return [FileType(
            id=f['id'], name=f['name'], size=f['size'] or 0,
            mime_type=f['mime_type'], modified_time=f['modified_time'], owned_by_me=f['owned_by_me'], shared=f['shared']
            
        ) for f in files]

    @strawberry.field
    def duplicate_groups(self) -> List[DuplicateGroup]:
        groups = get_duplicate_groups()
        return [DuplicateGroup(
            name=g['name'], size=g['size'], copies=g['copies'], ids=g['ids']
        ) for g in groups]

    @strawberry.field
    def largest_files(self, limit: int = 10) -> List[FileType]:
        files = get_all_files()
        sorted_files = sorted(files, key=lambda f: f['size'] or 0, reverse=True)
        return [FileType(
            id=f['id'], name=f['name'], size=f['size'] or 0,
            mime_type=f['mime_type'], modified_time=f['modified_time'], owned_by_me=f['owned_by_me'], shared=f['shared']
        ) for f in sorted_files[:limit]]


schema = strawberry.Schema(query=Query)
app = GraphQL(schema)