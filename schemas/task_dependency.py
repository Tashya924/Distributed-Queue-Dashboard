from pydantic import BaseModel, ConfigDict


class TaskDependencyBase(BaseModel):
    task_id: int
    depends_on_task_id: int


class TaskDependencyCreate(TaskDependencyBase):
    pass


class TaskDependencyRead(TaskDependencyBase):
    model_config = ConfigDict(from_attributes=True)
