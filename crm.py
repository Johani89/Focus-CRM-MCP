"""Shared, authenticated CRM command layer. All mutations are transactional."""
from datetime import date, datetime
from typing import Literal
from uuid import UUID, uuid4
from pydantic import BaseModel, ConfigDict, Field, ValidationError
import asyncpg
import json

Stage = Literal["New","Contacted","Appointment","Sold","Closed","Archived"]
TaskStatus = Literal["Open","Completed","Cancelled"]
class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
class Empty(Input): pass
class LeadId(Input):
    lead_id: UUID
class TaskId(Input):
    task_id: UUID
class LeadList(Input):
    search: str = Field(default="", max_length=120)
    stage: Stage | None = None
    limit: int = Field(default=100, ge=1, le=200)
    offset: int = Field(default=0, ge=0, le=1000000)
class LeadCreate(Input):
    name: str = Field(min_length=1,max_length=120)
    vehicle: str = Field(default="",max_length=160)
    source: str = Field(default="Manual",max_length=80)
    owner: str = Field(default="",max_length=120)
    email: str = Field(default="",max_length=200)
    phone: str = Field(default="",max_length=40)
    notes: str = Field(default="",max_length=4000)
    stage: Stage = "New"
class LeadUpdate(LeadId):
    name: str | None = Field(default=None,min_length=1,max_length=120)
    vehicle: str | None = Field(default=None,max_length=160)
    source: str | None = Field(default=None,max_length=80)
    owner: str | None = Field(default=None,max_length=120)
    email: str | None = Field(default=None,max_length=200)
    phone: str | None = Field(default=None,max_length=40)
    notes: str | None = Field(default=None,max_length=4000)
    stage: Stage | None = None
class TaskList(Input):
    lead_id: UUID | None = None
    status: TaskStatus | None = None
    limit: int = Field(default=100,ge=1,le=200)
    offset: int = Field(default=0,ge=0,le=1000000)
class TaskCreate(LeadId):
    title: str = Field(min_length=1,max_length=200)
    channel: Literal["Email","Text","Call","Other"] = "Email"
    due_date: date | None = None
class TaskUpdate(TaskId):
    title: str | None = Field(default=None,min_length=1,max_length=200)
    channel: Literal["Email","Text","Call","Other"] | None = None
    due_date: date | None = None
    status: TaskStatus | None = None
class TaskSetStatus(TaskId):
    status: TaskStatus
class CallQuery(Input):
    days: int = Field(default=1,ge=1,le=44)
    limit: int = Field(default=100,ge=1,le=1000)
    offset: int = Field(default=0,ge=0,le=1000000)
class AuditQuery(Input):
    limit: int = Field(default=50,ge=1,le=200)
    offset: int = Field(default=0,ge=0,le=1000000)

SCHEMA = """
CREATE TABLE IF NOT EXISTS crm_leads (
 id uuid PRIMARY KEY, name varchar(120) NOT NULL, vehicle varchar(160) NOT NULL DEFAULT '',
 source varchar(80) NOT NULL DEFAULT 'Manual', owner varchar(120) NOT NULL DEFAULT '',
 email varchar(200) NOT NULL DEFAULT '', phone varchar(40) NOT NULL DEFAULT '',
 notes text NOT NULL DEFAULT '', stage varchar(20) NOT NULL DEFAULT 'New'
 CHECK (stage IN ('New','Contacted','Appointment','Sold','Closed','Archived')),
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS crm_tasks (
 id uuid PRIMARY KEY, lead_id uuid NOT NULL REFERENCES crm_leads(id),
 title varchar(200) NOT NULL, channel varchar(12) NOT NULL DEFAULT 'Email'
 CHECK (channel IN ('Email','Text','Call','Other')),
 due_date date, status varchar(20) NOT NULL DEFAULT 'Open'
 CHECK (status IN ('Open','Completed','Cancelled')),
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS crm_audit (
 id bigserial PRIMARY KEY, command varchar(80) NOT NULL, entity_id uuid,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS crm_leads_stage_idx ON crm_leads(stage,updated_at);
CREATE INDEX IF NOT EXISTS crm_tasks_lead_idx ON crm_tasks(lead_id,status);
"""
class CommandError(Exception):
    def __init__(self,code,status=400):
        self.code,self.status=code,status
        super().__init__(code)

def clean(value):
    if isinstance(value,(UUID,date,datetime)): return str(value)
    if isinstance(value,(dict,asyncpg.Record)): return {k:clean(v) for k,v in dict(value).items()}
    if isinstance(value,list): return [clean(v) for v in value]
    return value

COMMANDS = {
 "overview": (Empty,False,"Read live CRM pipeline counts and open tasks."),
 "list_leads": (LeadList,False,"Search and paginate CRM leads."),
 "get_lead": (LeadId,False,"Read one CRM lead."),
 "create_lead": (LeadCreate,True,"Create a new CRM lead in DealerOS, not in VinSolutions."),
 "update_lead": (LeadUpdate,True,"Edit CRM lead fields or move its pipeline stage."),
 "archive_lead": (LeadId,True,"Archive a CRM lead without deleting its history."),
 "restore_lead": (LeadId,True,"Restore an archived lead to New."),
 "list_tasks": (TaskList,False,"List CRM follow-up tasks."),
 "get_task": (TaskId,False,"Read one follow-up task."),
 "create_task": (TaskCreate,True,"Create a follow-up task; does not send a message."),
 "update_task": (TaskUpdate,True,"Edit task details, due date or status."),
 "set_task_status": (TaskSetStatus,True,"Complete, reopen or cancel a follow-up task."),
 "audit_log": (AuditQuery,False,"Read recorded command names, entity IDs and timestamps."),
 "check_callbox": (Empty,False,"Verify the configured Car Wars account."),
 "call_summary": (CallQuery,False,"Read one page of live call direction counts from Car Wars.")
}

async def audit(conn,name,id):
    await conn.execute("INSERT INTO crm_audit(command,entity_id) VALUES($1,$2)",name,id)

async def db_command(conn,name,m):
    if name=="overview":
        counts=await conn.fetch("SELECT stage,count(*)::int AS count FROM crm_leads GROUP BY stage")
        tasks=await conn.fetchval("SELECT count(*)::int FROM crm_tasks WHERE status='Open'")
        return {"pipeline":{r["stage"]:r["count"] for r in counts},"open_tasks":tasks}
    if name=="list_leads":
        rows=await conn.fetch("""SELECT * FROM crm_leads WHERE
          ($1::text='' OR name ILIKE '%'||$1||'%' OR vehicle ILIKE '%'||$1||'%' OR owner ILIKE '%'||$1||'%')
          AND (($2::text IS NULL AND stage!='Archived') OR stage=$2)
          ORDER BY updated_at DESC,id LIMIT $3 OFFSET $4""",m.search,m.stage,m.limit,m.offset)
        return {"items":clean(rows),"offset":m.offset,"limit":m.limit}
    if name=="get_lead":
        row=await conn.fetchrow("SELECT * FROM crm_leads WHERE id=$1",m.lead_id)
    elif name=="create_lead":
        row=await conn.fetchrow("""INSERT INTO crm_leads(id,name,vehicle,source,owner,email,phone,notes,stage)
            VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9) RETURNING *""",
            uuid4(),m.name,m.vehicle,m.source,m.owner,m.email,m.phone,m.notes,m.stage)
    elif name=="update_lead":
        row=await conn.fetchrow("""UPDATE crm_leads SET name=coalesce($2,name),vehicle=coalesce($3,vehicle),
            source=coalesce($4,source),owner=coalesce($5,owner),email=coalesce($6,email),
            phone=coalesce($7,phone),notes=coalesce($8,notes),stage=coalesce($9,stage),
            updated_at=now() WHERE id=$1 RETURNING *""",
            m.lead_id,m.name,m.vehicle,m.source,m.owner,m.email,m.phone,m.notes,m.stage)
    elif name in ("archive_lead","restore_lead"):
        if name=="restore_lead":
            row=await conn.fetchrow("UPDATE crm_leads SET stage='New',updated_at=now() WHERE id=$1 AND stage='Archived' RETURNING *",m.lead_id)
        else:
            row=await conn.fetchrow("UPDATE crm_leads SET stage='Archived',updated_at=now() WHERE id=$1 RETURNING *",m.lead_id)
    elif name=="list_tasks":
        rows=await conn.fetch("""SELECT t.*,l.name AS lead_name FROM crm_tasks t JOIN crm_leads l ON l.id=t.lead_id
           WHERE ($1::uuid IS NULL OR t.lead_id=$1) AND ($2::text IS NULL OR t.status=$2)
           ORDER BY t.due_date NULLS LAST,t.updated_at DESC,t.id LIMIT $3 OFFSET $4""",m.lead_id,m.status,m.limit,m.offset)
        return {"items":clean(rows),"offset":m.offset,"limit":m.limit}
    elif name=="get_task":
        row=await conn.fetchrow("SELECT * FROM crm_tasks WHERE id=$1",m.task_id)
    elif name=="create_task":
        row=await conn.fetchrow("""INSERT INTO crm_tasks(id,lead_id,title,channel,due_date)
            SELECT $1,id,$3,$4,$5 FROM crm_leads WHERE id=$2 AND stage!='Archived' RETURNING *""",
            uuid4(),m.lead_id,m.title,m.channel,m.due_date)
    elif name=="update_task":
        row=await conn.fetchrow("""UPDATE crm_tasks SET title=coalesce($2,title),
            channel=coalesce($3,channel),due_date=CASE WHEN $4::boolean THEN $5::date ELSE due_date END,
            status=coalesce($6,status),updated_at=now() WHERE id=$1 RETURNING *""",
            m.task_id,m.title,m.channel,"due_date" in m.model_fields_set,m.due_date,m.status)
    elif name=="set_task_status":
        row=await conn.fetchrow("UPDATE crm_tasks SET status=$2,updated_at=now() WHERE id=$1 RETURNING *",m.task_id,m.status)
    elif name=="audit_log":
        rows=await conn.fetch("SELECT command,entity_id,created_at FROM crm_audit ORDER BY id DESC LIMIT $1 OFFSET $2",m.limit,m.offset)
        return {"items":clean(rows)}
    else:
        raise CommandError("unknown_command",404)
    if row is None: raise CommandError("entity_not_found_or_unavailable",404)
    if COMMANDS[name][1]: await audit(conn,name,row["id"])
    return clean(row)

async def startup_test(pool):
    async with pool.acquire() as conn:
        tx=conn.transaction()
        await tx.start()
        try:
            lead=await db_command(conn,"create_lead",LeadCreate(name="Synthetic startup check"))
            lid=UUID(lead["id"])
            assert (await db_command(conn,"get_lead",LeadId(lead_id=lid)))["id"]==str(lid)
            await db_command(conn,"update_lead",LeadUpdate(lead_id=lid,stage="Appointment"))
            task=await db_command(conn,"create_task",TaskCreate(lead_id=lid,title="Synthetic test"))
            tid=UUID(task["id"])
            await db_command(conn,"set_task_status",TaskSetStatus(task_id=tid,status="Completed"))
            assert (await db_command(conn,"get_task",TaskId(task_id=tid)))["status"]=="Completed"
            await db_command(conn,"update_task",TaskUpdate(task_id=tid,status="Open"))
            await db_command(conn,"archive_lead",LeadId(lead_id=lid))
            assert (await db_command(conn,"restore_lead",LeadId(lead_id=lid)))["stage"]=="New"
            await db_command(conn,"overview",Empty())
            await db_command(conn,"list_leads",LeadList(search="Synthetic startup check"))
            await db_command(conn,"list_tasks",TaskList(lead_id=lid))
            await db_command(conn,"audit_log",AuditQuery(limit=5))
        finally:
            await tx.rollback()
