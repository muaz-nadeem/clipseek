import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../../../shared/api/client";
import { HomePage } from "../pages/WorkspacePage";

vi.mock("../../../shared/api/client", () => ({
  askVideo: vi.fn(),
  deleteVideo: vi.fn(),
  listVideos: vi.fn(),
  reindexVideo: vi.fn(),
  uploadVideo: vi.fn(),
  mediaUrl: (path: string | null | undefined) => (path ? `http://api${path}` : undefined),
}));

vi.mock("../../auth/context/AuthProvider", () => ({
  useAuth: () => ({ email: "tester@example.com", logout: vi.fn() }),
}));

function video(status: string, extra: Partial<api.VideoStatus> = {}): api.VideoStatus {
  return {
    video_id: 7,
    filename: "gate-camera.mp4",
    status,
    duration: 125,
    error_message: null,
    created_at: "2026-09-27T00:00:00Z",
    indexed_at: null,
    progress: 0.4,
    object_count: 3,
    stream_url: "/videos/7/stream?token=t",
    playable: true,
    ...extra,
  };
}

function renderPage() {
  return render(
    <MemoryRouter>
      <HomePage />
    </MemoryRouter>,
  );
}

function chooseFile(container: HTMLElement, name = "gate-camera.mp4") {
  const input = container.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [new File(["x"], name, { type: "video/mp4" })] } });
}

describe("Workspace", () => {
  beforeEach(() => {
    vi.mocked(api.listVideos).mockResolvedValue([]);
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("uploads immediately with progress and selects the new video", async () => {
    let finishUpload!: (value: { video_id: number; filename: string; status: string }) => void;
    vi.mocked(api.uploadVideo).mockImplementation((_file, onProgress) => {
      onProgress?.(0.5);
      return new Promise((resolve) => (finishUpload = resolve));
    });
    const { container } = renderPage();
    await screen.findByText(/No footage yet/);
    chooseFile(container);

    expect(await screen.findByText("50%")).toBeTruthy();
    vi.mocked(api.listVideos).mockResolvedValue([video("processing")]);
    finishUpload({ video_id: 7, filename: "gate-camera.mp4", status: "queued" });

    expect(await screen.findByRole("heading", { name: "gate-camera.mp4" })).toBeTruthy();
    expect(screen.getAllByText(/Indexing 40%/).length).toBeGreaterThan(0);
    expect((screen.getByLabelText("Ask about this video") as HTMLInputElement).disabled).toBe(true);
  });

  it("rejects files that are not videos without uploading", async () => {
    const { container } = renderPage();
    await screen.findByText(/No footage yet/);
    chooseFile(container, "notes.txt");
    expect((await screen.findByRole("alert")).textContent).toMatch(/not a supported video/);
    expect(api.uploadVideo).not.toHaveBeenCalled();
  });

  it("asks a question and lists only the matching moments", async () => {
    vi.mocked(api.listVideos).mockResolvedValue([video("completed", { progress: 1 })]);
    vi.mocked(api.askVideo).mockResolvedValue({
      query: "when did a white car arrive?",
      interpreted_query: "a white car arrive",
      intent: "when",
      answer: "First at 00:12. 1 matching moment: 00:12.",
      distinct_objects: 1,
      time_range: [null, null],
      results: [{
        video_id: 7, start: 12, end: 20, start_label: "00:12", end_label: "00:20", match_time: 15,
        score: 0.3, relevance: 0.9, class_name: "car", label: "car", track_ids: [3],
        bounding_box: [0.1, 0.2, 0.4, 0.6], frame_url: "/videos/7/frame?t=15", clip_url: "/clips?video_id=7",
      }],
    });
    renderPage();
    const input = await screen.findByLabelText("Ask about this video");
    await waitFor(() => expect((input as HTMLInputElement).disabled).toBe(false));
    fireEvent.change(input, { target: { value: "when did a white car arrive?" } });
    fireEvent.click(screen.getByRole("button", { name: /Ask/ }));

    expect(await screen.findByText(/First at 00:12/)).toBeTruthy();
    expect(api.askVideo).toHaveBeenCalledWith("when did a white car arrive?", 7);
    expect(screen.getByText("00:12 – 00:20")).toBeTruthy();
    expect(screen.getByText(/90% match/)).toBeTruthy();
  });
});
