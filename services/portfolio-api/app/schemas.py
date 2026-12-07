from typing import List, Optional
from pydantic import BaseModel, Field


class ProfileUpdate(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=120)
    headline: str = Field(..., min_length=1, max_length=200)
    tagline: str = Field(default="", max_length=300)
    bio: str = Field(default="")
    location: str = Field(default="", max_length=120)
    email: str = Field(default="", max_length=160)
    github_url: str = Field(default="", max_length=250)
    linkedin_url: str = Field(default="", max_length=250)
    website_url: str = Field(default="", max_length=250)
    available_for_hire: bool = True
    avatar_initials: str = Field(default="DS", max_length=4)
    years_experience: str = Field(default="5+", max_length=20)


class Profile(ProfileUpdate):
    id: int = 1


class ExperienceIn(BaseModel):
    role: str = Field(..., min_length=1, max_length=160)
    company: str = Field(..., min_length=1, max_length=160)
    location: str = Field(default="", max_length=120)
    period: str = Field(..., min_length=1, max_length=80)
    is_current: bool = False
    summary: str = Field(default="")
    highlights: List[str] = Field(default_factory=list)
    technologies: List[str] = Field(default_factory=list)
    sort_order: int = 0


class Experience(ExperienceIn):
    id: int


class ProjectIn(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    subtitle: str = Field(default="", max_length=220)
    description: str = Field(default="")
    architecture_notes: str = Field(default="")
    repo_url: str = Field(default="", max_length=250)
    live_url: str = Field(default="", max_length=250)
    technologies: List[str] = Field(default_factory=list)
    featured: bool = True
    sort_order: int = 0


class Project(ProjectIn):
    id: int


class SkillItem(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    level: int = Field(default=90, ge=10, le=100)


class SkillGroupIn(BaseModel):
    category: str = Field(..., min_length=1, max_length=120)
    icon: str = Field(default="terminal", max_length=40)
    skills: List[SkillItem] = Field(default_factory=list)
    sort_order: int = 0


class SkillGroup(SkillGroupIn):
    id: int


class EducationIn(BaseModel):
    degree: str = Field(..., min_length=1, max_length=180)
    institution: str = Field(..., min_length=1, max_length=180)
    period: str = Field(default="", max_length=80)
    details: str = Field(default="")
    badge: str = Field(default="", max_length=80)
    sort_order: int = 0


class Education(EducationIn):
    id: int


class CVPayload(BaseModel):
    profile: Profile
    experiences: List[Experience]
    projects: List[Project]
    skill_groups: List[SkillGroup]
    educations: List[Education]
    served_by_pod: Optional[str] = None


class VisitBeacon(BaseModel):
    path: str = Field(default="/", max_length=120)
    referrer: str = Field(default="", max_length=200)
