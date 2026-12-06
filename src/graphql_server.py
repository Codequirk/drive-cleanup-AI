import strawberry
from strawberry.asgi import GraphQL
from .database import get_all_files, get_duplicate_groups, get_largest_files
from typing import List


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
    names: List[str]  # each copy's name; copies with the same checksum can be named differently
    size: int
    copies: int
    ids: List[str]
    owned_by_me: List[bool]  # one per copy, same order as ids


def to_file_type(f: dict) -> FileType:
    return FileType(**f)


@strawberry.type
class Query:
    @strawberry.field
    def all_files(self) -> List[FileType]:
        return [to_file_type(f) for f in get_all_files()]

    @strawberry.field
    def duplicate_groups(self) -> List[DuplicateGroup]:
        return [DuplicateGroup(
            name=g['name'], names=g['names'], size=g['size'], copies=g['copies'], ids=g['ids'],
            owned_by_me=g['owned_by_me']
        ) for g in get_duplicate_groups()]

    @strawberry.field
    def largest_files(self, limit: int = 10) -> List[FileType]:
        return [to_file_type(f) for f in get_largest_files(limit)]


schema = strawberry.Schema(query=Query)
app = GraphQL(schema)
