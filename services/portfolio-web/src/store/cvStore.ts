import {
  configureStore,
  createEntityAdapter,
  createSlice,
  type PayloadAction,
} from "@reduxjs/toolkit";
import {
  useDispatch,
  useSelector,
  useStore,
  type TypedUseSelectorHook,
} from "react-redux";
import type {
  CVPatchEvent,
  CVPayload,
  Education,
  Experience,
  Profile,
  Project,
  SkillGroup,
} from "@/types/cv";

const experiencesAdapter = createEntityAdapter<Experience>({
  sortComparer: (a, b) => a.sort_order - b.sort_order || b.id - a.id,
});

const projectsAdapter = createEntityAdapter<Project>({
  sortComparer: (a, b) => a.sort_order - b.sort_order || a.id - b.id,
});

const skillGroupsAdapter = createEntityAdapter<SkillGroup>({
  sortComparer: (a, b) => a.sort_order - b.sort_order || a.id - b.id,
});

const educationsAdapter = createEntityAdapter<Education>({
  sortComparer: (a, b) => a.sort_order - b.sort_order || b.id - a.id,
});

const profileSlice = createSlice({
  name: "profile",
  initialState: null as Profile | null,
  reducers: {
    setProfile: (_state, action: PayloadAction<Profile>) => action.payload,
  },
});

const experiencesSlice = createSlice({
  name: "experiences",
  initialState: experiencesAdapter.getInitialState(),
  reducers: {
    setAllExperiences: experiencesAdapter.setAll,
    upsertExperience: experiencesAdapter.upsertOne,
    removeExperience: experiencesAdapter.removeOne,
  },
});

const projectsSlice = createSlice({
  name: "projects",
  initialState: projectsAdapter.getInitialState(),
  reducers: {
    setAllProjects: projectsAdapter.setAll,
    upsertProject: projectsAdapter.upsertOne,
    removeProject: projectsAdapter.removeOne,
  },
});

const skillGroupsSlice = createSlice({
  name: "skillGroups",
  initialState: skillGroupsAdapter.getInitialState(),
  reducers: {
    setAllSkillGroups: skillGroupsAdapter.setAll,
    upsertSkillGroup: skillGroupsAdapter.upsertOne,
    removeSkillGroup: skillGroupsAdapter.removeOne,
  },
});

const educationsSlice = createSlice({
  name: "educations",
  initialState: educationsAdapter.getInitialState(),
  reducers: {
    setAllEducations: educationsAdapter.setAll,
    upsertEducation: educationsAdapter.upsertOne,
    removeEducation: educationsAdapter.removeOne,
  },
});

export interface LiveSyncState {
  connected: boolean;
  webPod: string | null;
  ssrApiPod: string | null;
  sseApiPod: string | null;
  eventCount: number;
  lastEventLabel: string | null;
  frameFlash: Record<string, number>;
}

const initialLiveSync: LiveSyncState = {
  connected: false,
  webPod: null,
  ssrApiPod: null,
  sseApiPod: null,
  eventCount: 0,
  lastEventLabel: null,
  frameFlash: {},
};

const liveSyncSlice = createSlice({
  name: "liveSync",
  initialState: initialLiveSync,
  reducers: {
    setConnectionState(
      state,
      action: PayloadAction<{ connected: boolean; sseApiPod?: string | null }>
    ) {
      state.connected = action.payload.connected;
      if (action.payload.sseApiPod !== undefined) {
        state.sseApiPod = action.payload.sseApiPod;
      }
    },
    markFrameUpdated(
      state,
      action: PayloadAction<{ key: string; label: string; ts: number }>
    ) {
      state.frameFlash[action.payload.key] = action.payload.ts;
      state.eventCount += 1;
      state.lastEventLabel = action.payload.label;
    },
  },
});

export const { setProfile } = profileSlice.actions;
export const { setAllExperiences, upsertExperience, removeExperience } =
  experiencesSlice.actions;
export const { setAllProjects, upsertProject, removeProject } =
  projectsSlice.actions;
export const { setAllSkillGroups, upsertSkillGroup, removeSkillGroup } =
  skillGroupsSlice.actions;
export const { setAllEducations, upsertEducation, removeEducation } =
  educationsSlice.actions;
export const { setConnectionState, markFrameUpdated } = liveSyncSlice.actions;

export function makeStore(initialCV: CVPayload, webPod: string | null) {
  const store = configureStore({
    reducer: {
      profile: profileSlice.reducer,
      experiences: experiencesSlice.reducer,
      projects: projectsSlice.reducer,
      skillGroups: skillGroupsSlice.reducer,
      educations: educationsSlice.reducer,
      liveSync: liveSyncSlice.reducer,
    },
    preloadedState: {
      profile: initialCV.profile,
      experiences: experiencesAdapter.setAll(
        experiencesAdapter.getInitialState(),
        initialCV.experiences
      ),
      projects: projectsAdapter.setAll(
        projectsAdapter.getInitialState(),
        initialCV.projects
      ),
      skillGroups: skillGroupsAdapter.setAll(
        skillGroupsAdapter.getInitialState(),
        initialCV.skill_groups
      ),
      educations: educationsAdapter.setAll(
        educationsAdapter.getInitialState(),
        initialCV.educations
      ),
      liveSync: {
        ...initialLiveSync,
        webPod,
        ssrApiPod: initialCV.served_by_pod || null,
      },
    },
  });

  return store;
}

export type AppStore = ReturnType<typeof makeStore>;
export type RootState = ReturnType<AppStore["getState"]>;
export type AppDispatch = AppStore["dispatch"];

export const useAppDispatch: () => AppDispatch = useDispatch;
export const useAppSelector: TypedUseSelectorHook<RootState> = useSelector;
export const useAppStore: () => AppStore = useStore;

export const experienceSelectors = experiencesAdapter.getSelectors<RootState>(
  (s) => s.experiences
);
export const projectSelectors = projectsAdapter.getSelectors<RootState>(
  (s) => s.projects
);
export const skillGroupSelectors = skillGroupsAdapter.getSelectors<RootState>(
  (s) => s.skillGroups
);
export const educationSelectors = educationsAdapter.getSelectors<RootState>(
  (s) => s.educations
);

export function applyGranularPatch(dispatch: AppDispatch, patch: CVPatchEvent) {
  const frameKey = `${patch.section}:${patch.id}`;
  const label = `${patch.section}#${patch.id} (${patch.action})`;

  switch (patch.section) {
    case "profile":
      if (patch.action === "upsert" && patch.data) {
        dispatch(setProfile(patch.data as Profile));
      }
      break;
    case "experiences":
      if (patch.action === "delete") {
        dispatch(removeExperience(patch.id));
      } else if (patch.data) {
        dispatch(upsertExperience(patch.data as Experience));
      }
      break;
    case "projects":
      if (patch.action === "delete") {
        dispatch(removeProject(patch.id));
      } else if (patch.data) {
        dispatch(upsertProject(patch.data as Project));
      }
      break;
    case "skill_groups":
      if (patch.action === "delete") {
        dispatch(removeSkillGroup(patch.id));
      } else if (patch.data) {
        dispatch(upsertSkillGroup(patch.data as SkillGroup));
      }
      break;
    case "educations":
      if (patch.action === "delete") {
        dispatch(removeEducation(patch.id));
      } else if (patch.data) {
        dispatch(upsertEducation(patch.data as Education));
      }
      break;
  }

  dispatch(markFrameUpdated({ key: frameKey, label, ts: patch.ts || Date.now() }));
}
