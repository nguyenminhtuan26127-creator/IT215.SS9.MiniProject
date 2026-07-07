import re
from datetime import datetime, timezone
from typing import Any, List, Optional

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

app = FastAPI(title="Team Task Manager API")

# ------------------------------------------------------------------
# In-memory "database"
# ------------------------------------------------------------------

tasks_db: List[dict] = [
    {
        "id": 1, 
        "title": "Thiet ke database Shop AI", 
        "description": "Xay dung bang va toi uu index", 
        "assignee": "QuyDev", 
        "priority": 1, 
        "status": "todo",
        "created_at": "2026-07-01T09:00:00Z"
    },
    {
        "id": 2, 
        "title": "Code bo API Authen", 
        "description": "Trien khai filter verify JWT token", 
        "assignee": "FixerQ", 
        "priority": 2, 
        "status": "done",
        "created_at": "2026-07-01T10:00:00Z"
    }
]

VALID_TASK_STATUS = {"todo", "in_progress", "done"}


def next_task_id() -> int:
    return (max((t["id"] for t in tasks_db), default=0)) + 1


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------
# Schemas
# ------------------------------------------------------------------

class TaskCreateSchema(BaseModel):
    title: str = Field(..., min_length=3, max_length=150)
    description: str = Field(..., min_length=1)
    assignee: str = Field(..., min_length=2)
    priority: int = Field(..., ge=1, le=5)


class TaskUpdateSchema(BaseModel):
    """Request body cho PUT /tasks/{task_id}.

    status được khai báo là str thường (không dùng Enum của Pydantic) vì đây
    là một ràng buộc nghiệp vụ (business rule -> lỗi 400/ERR-TASK-03),
    không phải lỗi định dạng dữ liệu đầu vào (422).
    """

    title: Optional[str] = Field(None, min_length=3, max_length=150)
    description: Optional[str] = Field(None, min_length=1)
    assignee: Optional[str] = Field(None, min_length=2)
    priority: Optional[int] = Field(None, ge=1, le=5)
    status: Optional[str] = None


class TaskPublicResponse(BaseModel):
    """DTO công khai - internal_notes KHÔNG được đưa vào đây."""

    id: int
    title: str
    description: str
    assignee: str
    priority: int
    status: str
    created_at: str


class SearchResultData(BaseModel):
    total: int
    items: List[TaskPublicResponse]


def to_public(task: dict) -> TaskPublicResponse:
    return TaskPublicResponse(
        id=task["id"],
        title=task["title"],
        description=task["description"],
        assignee=task["assignee"],
        priority=task["priority"],
        status=task["status"],
        created_at=task["created_at"],
    )


# ------------------------------------------------------------------
# Unified response envelope
# ------------------------------------------------------------------

def envelope(status_code: int, message: str, path: str, data: Any = None, error: Optional[str] = None) -> dict:
    return {
        "statusCode": status_code,
        "message": message,
        "data": data,
        "error": error,
        "timestamp": now_iso(),
        "path": path,
    }


class BusinessError(Exception):
    """Ngoại lệ nghiệp vụ nội bộ, mang theo mã lỗi chuẩn hóa (ERR-TASK-xx)."""

    def __init__(self, status_code: int, error_code: str, message: str, tech_detail: str):
        self.status_code = status_code
        self.error_code = error_code
        self.message = message
        self.tech_detail = tech_detail


def raise_business_error(status_code: int, error_code: str, message: str, tech_detail: str):
    raise BusinessError(status_code, error_code, message, tech_detail)


# ------------------------------------------------------------------
# Global exception handlers (không để lộ stack trace / OWASP A05)
# ------------------------------------------------------------------

@app.exception_handler(BusinessError)
def business_error_handler(request: Request, exc: BusinessError):
    body = envelope(
        status_code=exc.status_code,
        message=exc.message,
        path=request.url.path,
        data=None,
        error=f"{exc.error_code}: {exc.tech_detail}",
    )
    return JSONResponse(status_code=exc.status_code, content=body)


@app.exception_handler(HTTPException)
def http_exception_handler(request: Request, exc: HTTPException):
    body = envelope(
        status_code=exc.status_code,
        message=str(exc.detail),
        path=request.url.path,
        data=None,
        error=str(exc.detail),
    )
    return JSONResponse(status_code=exc.status_code, content=body)


@app.exception_handler(RequestValidationError)
def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = exc.errors()

    # ERR-TASK-02: lỗi riêng cho trường priority ngoài khoảng [1, 5]
    priority_error = next(
        (e for e in errors if "priority" in e.get("loc", ())),
        None,
    )
    if priority_error is not None:
        body = envelope(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            message="Lỗi: Mức độ ưu tiên công việc không hợp lệ (Phải từ 1 đến 5)!",
            path=request.url.path,
            data=None,
            error=(
                "ERR-TASK-02: Validation error: Priority field numerical bounds "
                "limits constraint violation. Value must be ge=1 and le=5."
            ),
        )
        return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, content=body)

    # ERR-VAL-422: lỗi định dạng / thiếu trường bắt buộc / sai kiểu path param
    detail_messages = "; ".join(e.get("msg", "Dữ liệu không hợp lệ.") for e in errors)
    body = envelope(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        message="Lỗi: Dữ liệu đầu vào sai định dạng hoặc thiếu trường bắt buộc!",
        path=request.url.path,
        data=None,
        error=(
            "ERR-VAL-422: Gateway validation error: Input json parameters datatype "
            f"hints mismatch or core required fields missing. Details: {detail_messages}"
        ),
    )
    return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, content=body)


@app.exception_handler(Exception)
def generic_exception_handler(request: Request, exc: Exception):
    # Không lộ stack trace / tên file / số dòng lỗi ra ngoài client (OWASP A05)
    body = envelope(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        message="Lỗi hệ thống không xác định. Vui lòng thử lại sau!",
        path=request.url.path,
        data=None,
        error="ERR-SYS-500: An unexpected internal server error occurred.",
    )
    return JSONResponse(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, content=body)


# ------------------------------------------------------------------
# 2.5 Search & Filter Tasks
# LƯU Ý: route này phải được khai báo TRƯỚC /tasks/{task_id}
# để tránh FastAPI hiểu nhầm "search" là một task_id.
# ------------------------------------------------------------------

@app.get("/tasks/search", tags=["Tasks"], status_code=status.HTTP_200_OK)
def search_tasks(request: Request, keyword: Optional[str] = None, status_filter: Optional[str] = None):
    status_param = request.query_params.get("status")

    result = tasks_db

    if keyword:
        pattern = re.compile(re.escape(keyword), re.IGNORECASE)
        result = [
            t for t in result
            if pattern.search(t["title"]) or pattern.search(t["assignee"])
        ]

    if status_param:
        result = [t for t in result if t["status"] == status_param]

    items = [to_public(t) for t in result]

    data = {"total": len(items), "items": items}

    return envelope(
        status_code=status.HTTP_200_OK,
        message="Tìm kiếm công việc thành công.",
        path=request.url.path,
        data=data,
        error=None,
    )


# ------------------------------------------------------------------
# 2.1 Create Task
# ------------------------------------------------------------------

@app.post("/tasks", tags=["Tasks"], status_code=status.HTTP_201_CREATED)
def create_task(payload: TaskCreateSchema, request: Request):
    if any(t["title"].strip().lower() == payload.title.strip().lower() for t in tasks_db):
        raise_business_error(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="ERR-TASK-01",
            message="Lỗi: Tiêu đề công việc này đã tồn tại trong nhóm!",
            tech_detail=(
                "Task conflict: Title field values duplicates an existing record "
                "in the temporary database storage."
            ),
        )

    new_task = {
        "id": next_task_id(),
        "title": payload.title,
        "description": payload.description,
        "assignee": payload.assignee,
        "priority": payload.priority,
        "status": "todo",
        "created_at": now_iso(),
        "internal_notes": "",
    }
    tasks_db.append(new_task)

    return envelope(
        status_code=status.HTTP_201_CREATED,
        message="Tạo mới công việc nhóm thành công!",
        path=request.url.path,
        data=to_public(new_task),
        error=None,
    )


# ------------------------------------------------------------------
# 2.2 Read Task Detail
# ------------------------------------------------------------------

@app.get("/tasks/{task_id}", tags=["Tasks"], status_code=status.HTTP_200_OK)
def get_task(task_id: int, request: Request):
    task = next((t for t in tasks_db if t["id"] == task_id), None)

    if task is None:
        raise_business_error(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="ERR-TASK-04",
            message="Lỗi: Không tìm thấy ID công việc yêu cầu trong hệ thống!",
            tech_detail=(
                "Resource missing error: Target task entity parameter [task_id] "
                "can not be located within current active database scope."
            ),
        )

    return envelope(
        status_code=status.HTTP_200_OK,
        message="Lấy thông tin công việc thành công.",
        path=request.url.path,
        data=to_public(task),
        error=None,
    )


# ------------------------------------------------------------------
# 2.3 Update Task
# ------------------------------------------------------------------

@app.put("/tasks/{task_id}", tags=["Tasks"], status_code=status.HTTP_200_OK)
def update_task(task_id: int, payload: TaskUpdateSchema, request: Request):
    task = next((t for t in tasks_db if t["id"] == task_id), None)

    if task is None:
        raise_business_error(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="ERR-TASK-04",
            message="Lỗi: Không tìm thấy ID công việc yêu cầu trong hệ thống!",
            tech_detail=(
                "Resource missing error: Target task entity parameter [task_id] "
                "can not be located within current active database scope."
            ),
        )

    if payload.status is not None and payload.status not in VALID_TASK_STATUS:
        raise_business_error(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="ERR-TASK-03",
            message="Lỗi: Trạng thái công việc cập nhật không đúng quy định!",
            tech_detail=(
                "Business logic error: Invalid task status value. Allowed "
                f"enumerated selection list: {sorted(VALID_TASK_STATUS)}."
            ),
        )

    # Nếu người dùng đổi title, vẫn phải đảm bảo không trùng với task khác
    if payload.title is not None:
        if any(
            t["title"].strip().lower() == payload.title.strip().lower() and t["id"] != task_id
            for t in tasks_db
        ):
            raise_business_error(
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code="ERR-TASK-01",
                message="Lỗi: Tiêu đề công việc này đã tồn tại trong nhóm!",
                tech_detail=(
                    "Task conflict: Title field values duplicates an existing "
                    "record in the temporary database storage."
                ),
            )
        task["title"] = payload.title

    if payload.description is not None:
        task["description"] = payload.description

    if payload.assignee is not None:
        task["assignee"] = payload.assignee

    if payload.priority is not None:
        task["priority"] = payload.priority

    if payload.status is not None:
        task["status"] = payload.status

    # id và created_at gốc luôn được giữ nguyên (không bị ghi đè)

    return envelope(
        status_code=status.HTTP_200_OK,
        message="Cập nhật công việc thành công.",
        path=request.url.path,
        data=to_public(task),
        error=None,
    )


# ------------------------------------------------------------------
# 2.4 Delete Task
# ------------------------------------------------------------------

@app.delete("/tasks/{task_id}", tags=["Tasks"], status_code=status.HTTP_204_NO_CONTENT)
def delete_task(task_id: int):
    index = next((i for i, t in enumerate(tasks_db) if t["id"] == task_id), None)

    if index is None:
        raise_business_error(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="ERR-TASK-04",
            message="Lỗi: Không tìm thấy ID công việc yêu cầu trong hệ thống!",
            tech_detail=(
                "Resource missing error: Target task entity parameter [task_id] "
                "can not be located within current active database scope."
            ),
        )

    tasks_db.pop(index)

    # 204 No Content: body phải hoàn toàn rỗng theo chuẩn RESTful
    return Response(status_code=status.HTTP_204_NO_CONTENT)
