"""Conservative PostgreSQL AST policy. No database calls or semantic verdict.

Only canonical output of an accepted tree may be considered by the future
restricted executor. Never execute the original string. This is not a sandbox.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
import sqlglot
from sqlglot import exp
from sqlglot.errors import ErrorLevel
from sqlglot.optimizer.scope import traverse_scope,Scope
from tracefault.sql_lab.schema import TABLES
from tracefault.sql_lab.seeds import SNAPSHOTS

VERSION="sql-policy-v1"
PARSER_VERSION="28.9.0"
MAX_BYTES=16384
MAX_NODES=500
MAX_DEPTH=40
# Explicit positive grammar. New AST nodes require review, not implicit permission.
NODES=frozenset("""Select From Table TableAlias Identifier Column Star Alias Literal Null Boolean
Where Join Group Having Order Ordered Limit Offset Distinct With CTE Subquery
Paren Tuple NullSafeEQ DPipe And Or Not EQ NEQ GT GTE LT LTE Is In Between Like ILike Exists
Add Sub Mul Div Mod Neg Case If Count Sum Avg Min Max Coalesce Nullif
Rank DenseRank RowNumber Lag Lead Window WindowSpec Filter
Cast DataType DataTypeParam AtTimeZone Extract ToChar TimeToStr
Union Intersect Except Collate""".split())
# SQLGlot 28.9 routes these explicit grammar nodes through its Func base class.
FUNCTIONS=frozenset("""Count Sum Avg Min Max Coalesce Nullif Rank DenseRank RowNumber
Lag Lead If Case And Or Not Exists Cast Extract ToChar TimeToStr
Collate Add Sub Mul Div Mod Neg""".split())
TYPES=frozenset({"INT","BIGINT","SMALLINT","DECIMAL","TEXT","VARCHAR","DATE","TIMESTAMP","TIMESTAMPTZ","BOOLEAN"})
IDENT=re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
SELECT_ARGS=frozenset({"expressions","from_","where","joins","group","having","order","limit","offset","distinct","with_"})
SET_ARGS=frozenset({"this","expression","distinct","order","limit","offset","with_"})

@dataclass(frozen=True)
class Decision:
    allowed:bool
    code:str
    canonical_sql:str|None=None
    relations:tuple[str,...]=()
    functions:tuple[str,...]=()
    policy_version:str=VERSION
    input_sha256:str|None=None
    policy_sha256:str|None=None

class Denied(Exception): pass

def require(condition,code):
    if not condition: raise Denied(code)

def policy_digest(snapshot,relations):
    return sha256(json.dumps({"version":VERSION,"parser":PARSER_VERSION,"snapshot":snapshot,
        "relations":sorted(relations),"nodes":sorted(NODES),"functions":sorted(FUNCTIONS),
        "types":sorted(TYPES),"limits":[MAX_BYTES,MAX_NODES,MAX_DEPTH]},sort_keys=True,separators=(",",":")).encode()).hexdigest()

def active_args(node):
    return {k for k,v in node.args.items() if v is not None and v is not False and v!=[]}

def name(node):
    require(isinstance(node,exp.Identifier) and IDENT.fullmatch(node.this) is not None,"IDENTIFIER_DENIED")
    return node.this if node.args.get("quoted") else node.this.lower()

def inspect(tree,snapshot,allowed):
    require(isinstance(tree,(exp.Select,exp.Union,exp.Intersect,exp.Except)),"STATEMENT_DENIED")
    relations=set();functions=set();physical=set();all_tables=set()
    stack=[(tree,1)];count=0
    while stack:
        node,depth=stack.pop();count+=1
        require(count<=MAX_NODES and depth<=MAX_DEPTH,"COMPLEXITY_LIMIT")
        kind=type(node).__name__
        require(kind in NODES,"UNSUPPORTED_NODE")
        require(not node.comments,"COMMENTS_DENIED")
        if isinstance(node,exp.Func):
            require(kind in FUNCTIONS,"FUNCTION_DENIED")
            functions.add(kind)
        if isinstance(node,exp.Identifier): name(node)
        if isinstance(node,exp.Select):
            require(active_args(node)<=SELECT_ARGS,"SELECT_MODIFIER_DENIED")
        elif isinstance(node,(exp.Union,exp.Intersect,exp.Except)):
            require(active_args(node)<=SET_ARGS,"SET_MODIFIER_DENIED")
        elif isinstance(node,exp.Table):
            require(active_args(node)<={"this","db","alias"} and isinstance(node.this,exp.Identifier),"RELATION_DENIED")
            all_tables.add(id(node))
        elif isinstance(node,exp.Column):
            require(active_args(node)<={"this","table"},"COLUMN_QUALIFICATION_DENIED")
        elif isinstance(node,exp.With):
            require(not node.args.get("recursive"),"RECURSION_DENIED")
        elif isinstance(node,exp.CTE):
            require(isinstance(node.this,(exp.Select,exp.Union,exp.Intersect,exp.Except)),"CTE_DENIED")
        elif isinstance(node,exp.DataType):
            require(node.this.name in TYPES,"TYPE_DENIED")
        elif isinstance(node,exp.Collate):
            require(isinstance(node.expression,exp.Identifier) and node.expression.this=="C","COLLATION_DENIED")
        elif isinstance(node,exp.Join):
            require(active_args(node)<={"this","on","using","side","kind"},"JOIN_DENIED")
            require(str(node.args.get("side") or "").upper() in ("","LEFT","RIGHT","FULL"),"JOIN_DENIED")
            require(str(node.args.get("kind") or "").upper() in ("","INNER","OUTER","CROSS"),"JOIN_DENIED")
        elif isinstance(node,(exp.Limit,exp.Offset)):
            v=node.expression
            require(isinstance(v,exp.Literal) and not v.is_string and str(v.this).isdigit() and int(v.this)<=10000,"LIMIT_DENIED")
            require(active_args(node)<={"expression"},"LIMIT_DENIED")
        for child in node.iter_expressions(): stack.append((child,depth+1))
    # Resolve actual physical relations versus lexically scoped CTE aliases.
    covered=set()
    for scope in traverse_scope(tree):
        for _,(node,source) in scope.selected_sources.items():
            if isinstance(node,exp.Table): covered.add(id(node))
            if isinstance(source,Scope):
                if isinstance(node,exp.Table):
                    require(not node.db and not node.catalog,"QUALIFIED_CTE_DENIED")
                continue
            require(isinstance(source,exp.Table) and isinstance(node,exp.Table),"RELATION_DENIED")
            physical.add(id(node))
            table=name(source.this)
            require(table in allowed,"RELATION_DENIED")
            if source.args.get("db") is not None:
                require(name(source.args["db"])==snapshot,"SCHEMA_DENIED")
            relations.add(snapshot+"."+table)
    require(covered==all_tables,"UNRESOLVED_RELATION")
    # Bind only physical relation names to the chosen snapshot. Never trust search_path.
    for node in tree.find_all(exp.Table):
        if id(node) in physical:
            node.set("db",exp.to_identifier(snapshot,quoted=True))
            node.set("this",exp.to_identifier(name(node.this),quoted=True))
    return tuple(sorted(relations)),tuple(sorted(functions))

def validate(sql,*,snapshot,allowed_relations=None):
    raw_hash=None;digest=None
    try:
        require(sqlglot.__version__==PARSER_VERSION,"PARSER_VERSION_MISMATCH")
        require(snapshot in SNAPSHOTS,"SNAPSHOT_DENIED")
        require(allowed_relations is None or isinstance(allowed_relations,(tuple,list,set,frozenset)),"POLICY_INVALID")
        allowed=frozenset(TABLES if allowed_relations is None else allowed_relations)
        require(allowed<=frozenset(TABLES),"POLICY_INVALID")
        digest=policy_digest(snapshot,allowed)
        require(type(sql) is str and bool(sql.strip()),"EMPTY_SQL")
        encoded=sql.encode("utf-8");require(len(encoded)<=MAX_BYTES,"SIZE_LIMIT")
        raw_hash=sha256(encoded).hexdigest()
        require(not any(ord(ch)<32 and ch not in "\t\r\n" for ch in sql),"CONTROL_CHARACTER")
        trees=sqlglot.parse(sql,read="postgres",error_level=ErrorLevel.RAISE)
        require(len(trees)==1 and trees[0] is not None,"MULTI_STATEMENT_DENIED")
        tree=trees[0]
        relations,functions=inspect(tree,snapshot,allowed)
        rendered=tree.sql(dialect="postgres",unsupported_level=ErrorLevel.RAISE,comments=False)
        again=sqlglot.parse(rendered,read="postgres",error_level=ErrorLevel.RAISE)
        require(len(again)==1 and again[0] is not None,"ROUNDTRIP_DENIED")
        r2,f2=inspect(again[0],snapshot,allowed)
        require((r2,f2)==(relations,functions) and again[0].sql(dialect="postgres",unsupported_level=ErrorLevel.RAISE,comments=False)==rendered,"ROUNDTRIP_DENIED")
        return Decision(True,"ALLOWED",rendered,relations,functions,input_sha256=raw_hash,policy_sha256=digest)
    except Denied as exc: code=str(exc)
    except Exception: code="PARSE_OR_VALIDATION_ERROR"
    return Decision(False,code,input_sha256=raw_hash,policy_sha256=digest)
