# API 목록

경로 앞에 `/api/v1`을 붙인다. 표에는 전체 설계 경로가 포함된다. 실제 제공 범위는 [구현 상태](../docs/implementation-status.md)에서 확인한다.

| Method | Path | 목적 | Request | Response | HTTP |
|---|---|---|---|---|---|
| GET | /health | Service health | — | Health | 200 |
| GET | /capabilities | Registered capabilities | — | Capabilities | 200 |
| GET | /projects | List authorized projects | — | Project | 200 |
| POST | /projects | Create project | CreateProject | Project | 201 |
| GET | /projects/{project_id} | Get project | — | Project | 200 |
| PATCH | /projects/{project_id} | Update name or data policy as owner | UpdateProject | Project | 200 |
| GET | /projects/{project_id}/membership | Read own role | — | Member | 200 |
| POST | /projects/{project_id}/clones | Clone pinned context into a new project | CloneProject | Job | 202 |
| GET | /projects/{project_id}/members | List project members | — | Member | 200 |
| PUT | /projects/{project_id}/members/{user_id} | Set existing account role; no automatic invitation message | SetMember | Member | 200 |
| GET | /projects/{project_id}/sources | List immutable source versions | — | SourceVersion | 200 |
| POST | /projects/{project_id}/uploads | Reserve private upload | UploadRequest | UploadSession | 201 |
| PUT | /projects/{project_id}/uploads/{upload_id}/content | Verify signature, length and hash of reserved bytes | application/octet-stream | BytesStored | 200 |
| POST | /projects/{project_id}/uploads/finalize | Verify uploaded bytes and hash | FinalizeUpload | SourceVersion | 200 |
| GET | /projects/{project_id}/sources/{source_version_id} | Get source metadata | — | SourceVersion | 200 |
| GET | /projects/{project_id}/sources/{source_version_id}/download | Authorized short-lived source URL | — | DownloadLink | 200 |
| GET | /projects/{project_id}/sources/{source_version_id}/content | Download original with ticket and current authorization | — | application/octet-stream | 200 |
| POST | /projects/{project_id}/cad/conversions | Register archived DWG and local DXF hashes, tool and handle audit | CadConversionRequest | CadConversion | 201 |
| GET | /projects/{project_id}/cad/conversions | List immutable conversion records | — | CadConversionPage | 200 |
| GET | /projects/{project_id}/cad/conversions/{conversion_id} | Read one conversion and its reported losses | — | CadConversion | 200 |
| POST | /projects/{project_id}/cad/bundles | Bind reviewed XREF placements to selected project drawing versions | CadBundleRequest | CadBundle | 201 |
| GET | /projects/{project_id}/cad/bundles | List drawing bundles and their registration states | — | CadBundlePage | 200 |
| GET | /projects/{project_id}/cad/bundles/{bundle_id} | Read the immutable placements, spaces and transforms | — | CadBundle | 200 |
| GET | /projects/{project_id}/sources/{source_id}/cad-definitions | Read source-scoped display definitions for the pinned reader edition | — | CadDefinitionSet | 200 |
| GET | /projects/{project_id}/geometry-assets/{asset_id}/content | Read original IFC element or display triangles | — | application/octet-stream | 200 |
| POST | /projects/{project_id}/imports | Run import adapter | ImportRequest | Job | 202 |
| GET | /projects/{project_id}/imports/{import_result_id} | Get completeness and mapping warnings | — | ImportResult | 200 |
| GET | /projects/{project_id}/imports/{import_result_id}/candidates | Page candidates or open one exact candidate_id in this project and import | — | PageImportCandidate | 200 |
| POST | /projects/{project_id}/imports/{import_result_id}/change-sets | Build reviewed import ChangeSet, without applying | AcceptImport | ChangeSet | 201 |
| POST | /projects/{project_id}/calibrations | Record reviewed calibration version | Calibration | Calibration | 201 |
| GET | /projects/{project_id}/calibrations/{calibration_version_id} | Read pinned calibration and transform | — | Calibration | 200 |
| POST | /projects/{project_id}/mapping-profiles | Create immutable input mapping profile | MappingProfile | MappingProfile | 201 |
| GET | /projects/{project_id}/mapping-profiles/{mapping_profile_id} | Read input mapping profile | — | MappingProfile | 200 |
| GET | /projects/{project_id}/evidence/{evidence_id} | Resolve exact source anchor | — | EvidenceAnchor | 200 |
| POST | /projects/{project_id}/requirement-extractions | Extract candidates with real model adapter | ExtractRequest | Job | 202 |
| GET | /projects/{project_id}/requirement-extractions | List extraction jobs and their source versions | — | PageExtractionJob | 200 |
| GET | /projects/{project_id}/requirement-extractions/{extraction_run_id} | Read extraction run and candidate IDs | — | RequirementExtractionResult | 200 |
| GET | /projects/{project_id}/requirement-candidates/{requirement_candidate_id} | Read proposed requirement and evidence | — | RequirementCandidate | 200 |
| POST | /projects/{project_id}/requirement-candidates/{requirement_candidate_id}/conflicts | Compare a reviewed candidate with other candidates and active requirements | CheckRequirementCandidate | RequirementConflictCheck | 200 |
| PUT | /projects/{project_id}/requirement-candidates/{requirement_candidate_id}/review | Record reviewer decision, edits and reason | ReviewRequirement | RequirementDecision | 200 |
| GET | /projects/{project_id}/requirement-decisions/{review_id} | Read immutable decision and its reviewer | — | RequirementDecision | 200 |
| GET | /projects/{project_id}/requirement-sets | List immutable requirement sets | — | PageRequirementSet | 200 |
| POST | /projects/{project_id}/requirement-sets | Save reviewed requirement set version | CreateRequirementSet | RequirementSet | 201 |
| POST | /projects/{project_id}/requirement-sets/preview | Check the approved items selected for publication | CreateRequirementSet | RequirementConflictCheck | 200 |
| GET | /projects/{project_id}/requirement-sets/{requirement_set_version_id} | Read immutable requirement set | — | RequirementSet | 200 |
| POST | /projects/{project_id}/rule-packs | Create rule pack after registry and authority checks | RulePack | RulePack | 201 |
| GET | /projects/{project_id}/rule-packs/{rule_pack_version_id} | Read immutable rule pack | — | RulePack | 200 |
| POST | /projects/{project_id}/catalogs | Create typed catalog version | CatalogVersion | CatalogVersion | 201 |
| GET | /projects/{project_id}/catalogs/{catalog_version_id} | Read catalog version | — | CatalogVersion | 200 |
| POST | /projects/{project_id}/analysis-profiles | Create analysis profile version | AnalysisProfile | AnalysisProfile | 201 |
| GET | /projects/{project_id}/analysis-profiles/{analysis_profile_version_id} | Read analysis profile | — | AnalysisProfile | 200 |
| POST | /projects/{project_id}/source-manifests | Create pinned source manifest | SourceManifest | SourceManifest | 201 |
| GET | /projects/{project_id}/source-manifests/{source_manifest_version_id} | Read pinned source manifest | — | SourceManifest | 200 |
| GET | /projects/{project_id}/geometry-assets/{asset_id} | Read canonical geometry asset metadata | — | GeometryAssetRef | 200 |
| GET | /projects/{project_id}/geometry-assets/{asset_id}/download | Read authorized canonical geometry bytes | — | DownloadLink | 200 |
| GET | /projects/{project_id}/branches | List available branch heads and evaluated alternatives | — | PageBranch | 200 |
| POST | /projects/{project_id}/branches | Branch from a pinned context | CreateBranch | Branch | 201 |
| GET | /projects/{project_id}/branches/{branch_id} | Get active context and branch ETag | — | Branch | 200 |
| PUT | /projects/{project_id}/branches/{branch_id}/context | Activate metadata tuple atomically; scene must equal current head | ActivateContext | Branch | 200 |
| GET | /projects/{project_id}/scenes/{scene_revision_id} | Get immutable canonical scene | — | SceneRevision | 200 |
| GET | /projects/{project_id}/scenes/{revision_id}/facades | Review CAD facade support for a fixed scene | — | FacadeReview | 200 |
| GET | /projects/{project_id}/scenes/{revision_id}/building-lines | Inspect placed original paths and measured exterior support | wall_review | BuildingLineReview | 200 |
| GET | /projects/{project_id}/scenes/{revision_id}/building-details | Inspect exterior evidence pinned to the saved drawing assignment | binding_sha256, branch_id, review_context_id | BuildingDetailReview | 200 |
| GET | /projects/{project_id}/scenes/{revision_id}/landscape-binding | Recover exact saved drawing evidence or explain why review is needed | branch_id, review_context_id | SiteConnection | 200 |
| POST | /projects/{project_id}/scenes/{revision_id}/landscape-binding | Check the four roles or create a new immutable connection decision | SiteLinkRequest | SiteLinkResponse | 200 |
| GET | /projects/{project_id}/scenes/{revision_id}/landscape | Read a confirmed assignment or explicitly compare a candidate without approval rights | green, primary, planting, facility, branch_id, review_context_id, comparison | SiteStudy | 200 |
| GET | /projects/{project_id}/contexts/{review_context_id} | Get pinned review context | — | ReviewContext | 200 |
| POST | /projects/{project_id}/change-sets | Create typed manual or proposed commands | ChangeSet | ChangeSet | 201 |
| GET | /projects/{project_id}/change-sets/{change_set_id} | Read changes before applying | — | ChangeSet | 200 |
| POST | /projects/{project_id}/change-sets/{change_set_id}/preview | Validate and summarize exact change payload | — | ChangePreview | 200 |
| POST | /projects/{project_id}/branches/{branch_id}/change-sets/{change_set_id}/apply | CAS and atomic command commit | ApplyRequest | CommandReceipt | 200 |
| POST | /projects/{project_id}/branches/{branch_id}/undo-proposals | Prepare inverse commands at current context | UndoRequest | ChangeSet | 201 |
| GET | /projects/{project_id}/branches/{branch_id}/receipts/latest | Find actor's latest undoable edit | — | LatestReceipt | 200 |
| POST | /projects/{project_id}/merge-previews | Three-way merge with explicit conflicts | MergePreviewRequest | MergePreview | 200 |
| POST | /projects/{project_id}/proposals | Interpret natural-language change request | CreateProposal | Job | 202 |
| GET | /projects/{project_id}/proposals/{proposal_id} | Read model proposal and clarifications | — | Proposal | 200 |
| POST | /projects/{project_id}/proposals/{proposal_id}/revisions | Revise selected proposal values and issue a new ChangeSet for preview | ReviseProposal | Proposal | 201 |
| POST | /projects/{project_id}/generations | Generate constrained distinct alternatives | CreateGeneration | Job | 202 |
| GET | /projects/{project_id}/generations | Page through summaries of runs on one branch | — | GenerationPage | 200 |
| GET | /projects/{project_id}/generations/{generation_run_id} | Read solver status and alternatives | — | GenerationResult | 200 |
| POST | /projects/{project_id}/generations/{generation_run_id}/alternatives/{alternative_id}/revisions | Re-evaluate an amended command list in a new immutable candidate | ReviseAlternative | GenerationResult | 201 |
| POST | /projects/{project_id}/generations/{generation_run_id}/comparisons | Score versions of the same candidates with different weights | CompareGeneration | GenerationComparison | 201 |
| GET | /projects/{project_id}/generations/{generation_run_id}/comparisons/{comparison_id} | Restore a comparison with its original weights and alternatives | — | GenerationComparison | 200 |
| POST | /projects/{project_id}/checks | Check fixed review context | CreateCheck | Job | 202 |
| GET | /projects/{project_id}/checks | List checks on the selected branch | — | PageCheckRun | 200 |
| GET | /projects/{project_id}/checks/{check_run_id} | Get run and immutable findings | — | CheckRun | 200 |
| POST | /projects/{project_id}/analyses | Run registered analysis against context | CreateAnalysis | Job | 202 |
| GET | /projects/{project_id}/analyses/{analysis_run_id} | Get assumptions and analysis metrics | — | AnalysisRun | 200 |
| POST | /projects/{project_id}/quantities | Compute quantities and scoped price totals | CreateCheck | Job | 202 |
| GET | /projects/{project_id}/quantities | List quantity results on the selected branch | — | PageQuantityResult | 200 |
| GET | /projects/{project_id}/quantities/{quantity_run_id} | Get versioned quantities | — | QuantityResult | 200 |
| POST | /projects/{project_id}/comparisons | Compare contexts with compatibility checks | CreateComparison | Comparison | 200 |
| GET | /projects/{project_id}/issues | List authorized review issues | — | Issue | 200 |
| POST | /projects/{project_id}/issues | Create anchored issue | CreateIssue | Issue | 201 |
| PATCH | /projects/{project_id}/issues/{issue_id} | Update human disposition without changing findings | UpdateIssue | Issue | 200 |
| GET | /projects/{project_id}/issues/{issue_id}/comments | Read issue comments | — | Comment | 200 |
| POST | /projects/{project_id}/issues/{issue_id}/comments | Create project comment | CreateComment | Comment | 201 |
| POST | /projects/{project_id}/review-requests | Request in-app review; no unsolicited external message | CreateReviewRequest | ReviewRequest | 201 |
| POST | /projects/{project_id}/approvals | Record current-branch context-scoped planning decision with CAS | CreateApproval | Approval | 201 |
| GET | /projects/{project_id}/approvals | Read decisions and pinned context | — | Approval | 200 |
| POST | /projects/{project_id}/exports | Build fixed-context report or media | CreateExport | Job | 202 |
| GET | /projects/{project_id}/artifacts/{artifact_id} | Read immutable export manifest | — | Artifact | 200 |
| GET | /projects/{project_id}/artifacts/{artifact_id}/download | Authorized short-lived export URL | — | DownloadLink | 200 |
| GET | /projects/{project_id}/briefing | Meeting for the selected branch and saved context | branch_id, review_context_id | Briefing | 200 |
| GET | /projects/{project_id}/exports | Authorized output job history by branch | branch_id, cursor | ExportPage | 200 |
| GET | /projects/{project_id}/exports/reopen | Verify local JSON digest and reopen its archived scene | sha256 | Artifact | 200 |
| GET | /projects/{project_id}/artifacts/{artifact_id}/content | Actor-bound ticket, current policy and SHA-256 checked | ticket | binary | 200 |
| POST | /projects/{project_id}/share-links | Create explicit read-only expiring snapshot link | CreateShare | ShareLink | 201 |
| DELETE | /projects/{project_id}/share-links/{share_id} | Revoke snapshot link | — | ShareLink | 200 |
| GET | /projects/{project_id}/jobs/{job_id} | Read durable job status | — | Job | 200 |
| GET | /projects/{project_id}/jobs | List project import jobs and their input versions | — | PageImportJob | 200 |
| POST | /projects/{project_id}/jobs/{job_id}/retry | Retry failed or cancelled import or environmental analysis as a new attempt | — | Job | 200 |
| POST | /projects/{project_id}/jobs/{job_id}/cancel | Request cancellation; no scene mutation | CancelRequest | Job | 200 |
| GET | /projects/{project_id}/events | Cursor replay of project events | — | Event | 200 |
| GET | /projects/{project_id}/events/stream | SSE stream with project-ordered Last-Event-ID replay | — | Event | 200 |
| GET | /projects/{project_id}/dependency-graphs | List project dependency graph versions | — | PageDependencyGraphVersion | 200 |
| POST | /projects/{project_id}/dependency-graphs | Register an immutable dependency graph version | CreateDependencyGraph | DependencyGraphVersion | 201 |
| GET | /projects/{project_id}/dependency-graphs/{graph_id} | Read an exact dependency graph version | — | DependencyGraphVersion | 200 |
| GET | /projects/{project_id}/provenance | List project data provenance versions | — | PageDataProvenance | 200 |
| POST | /projects/{project_id}/provenance | Register an immutable data provenance version | CreateDataProvenance | DataProvenance | 201 |
| GET | /projects/{project_id}/provenance/{provenance_id} | Read an exact data provenance version | — | DataProvenance | 200 |
| GET | /projects/{project_id}/landscape-records | List project landscape record versions | — | PageLandscapeRecord | 200 |
| POST | /projects/{project_id}/landscape-records | Register an immutable landscape record version | CreateLandscapeRecord | LandscapeRecord | 201 |
| GET | /projects/{project_id}/landscape-records/{record_id} | Read an exact landscape record version | — | LandscapeRecord | 200 |
| GET | /projects/{project_id}/economic-inputs | List project economic input versions | — | PageEconomicInputVersion | 200 |
| POST | /projects/{project_id}/economic-inputs | Register an immutable economic input version | CreateEconomicInput | EconomicInputVersion | 201 |
| GET | /projects/{project_id}/economic-inputs/{input_id} | Read an exact economic input version | — | EconomicInputVersion | 200 |
| GET | /projects/{project_id}/impact-bases | List project impact basis versions | — | PageImpactBasisVersion | 200 |
| POST | /projects/{project_id}/impact-bases | Register an immutable impact basis version | CreateImpactBasis | ImpactBasisVersion | 201 |
| GET | /projects/{project_id}/impact-bases/{basis_id} | Read an exact impact basis version | — | ImpactBasisVersion | 200 |
| POST | /projects/{project_id}/dependency-graphs/{graph_id}/reviews | Record edge review decisions in a new draft version | ReviewDependencyGraph | DependencyGraphVersion | 201 |
| POST | /projects/{project_id}/dependency-graphs/{graph_id}/publish | Publish verified edges in a new graph version | PublishDependencyGraph | DependencyGraphVersion | 201 |
| POST | /projects/{project_id}/provenance/{provenance_id}/reviews | Record provenance review in a new version | ReviewDataProvenance | DataProvenance | 201 |
| GET | /projects/{project_id}/branches/{branch_id}/impact-basis | Read branch business basis independently of its spatial context | — | BranchImpactBasis | 200 |
| PUT | /projects/{project_id}/branches/{branch_id}/impact-basis | Activate or clear a business basis at the reviewed branch version | ActivateImpactBasis | ImpactBasisReceipt | 200 |
| GET | /projects/{project_id}/branches/{branch_id}/impact-basis/history | List immutable basis activation receipts | — | PageImpactBasisReceipt | 200 |
| POST | /data-packs/{pack_id}/imports | Import a registered synthetic pack into a new owned project | ImportP1DataPack | P1DataPack | 201 |
| GET | /projects/{project_id}/data-packs/{pack_id} | Read the manifest and immutable file/record references of an imported pack | — | P1DataPack | 200 |
| GET | /projects/{project_id}/ai-provider | Read AI provider and shared Claude budget | — | AiProviderConfig | 200 |
| GET | /projects/{project_id}/jobs/{job_id}/ai-usage | Read versioned AI execution usage | — | AiExecutionUsage | 200 |
| GET | /projects/{project_id}/change-impact-runs | List immutable change impact results | — | PageChangeImpactRun | 200 |
| POST | /projects/{project_id}/change-impact-runs | Queue a reviewed change impact comparison | CreateChangeImpactRun | Job | 202 |
| GET | /projects/{project_id}/change-impact-runs/{run_id} | Read an exact change impact result | — | ChangeImpactRun | 200 |
| GET | /projects/{project_id}/field-changes | Read field requests on this branch | — | FieldChangePage | 200 |
| POST | /projects/{project_id}/field-changes | Register an immutable field request | CreateFieldChange | FieldChangeRecord | 201 |
| GET | /projects/{project_id}/field-changes/{field_id} | Read the request, revisions, decisions and actions | — | FieldChangeRecord | 200 |
| POST | /projects/{project_id}/field-changes/{field_id}/revisions | Append a field request revision | ReviseFieldChange | FieldChangeRecord | 200 |
| POST | /projects/{project_id}/field-changes/{field_id}/decisions | Record a decision on the reviewed request and preview | DecideFieldChange | FieldChangeRecord | 200 |
| POST | /projects/{project_id}/field-changes/{field_id}/actions | Report or verify field work and supporting evidence | ReportFieldAction | FieldChangeRecord | 200 |
| POST | /projects/{project_id}/field-changes/{field_id}/apply | Apply the approved preview and connect its actual receipt | ApplyFieldChange | FieldChangeRecord | 200 |
| GET | /projects/{project_id}/as-built-mappings | Read reviewed as-built submissions on this branch | — | AsBuiltMappingPage | 200 |
| POST | /projects/{project_id}/as-built-mappings | Publish the document set, mapping and its review coverage | AsBuiltMappingInput | AsBuiltMappingVersion | 201 |
| GET | /projects/{project_id}/as-built-mappings/{mapping_id} | Read a specific immutable submission version | — | AsBuiltMappingVersion | 200 |
| POST | /projects/{project_id}/as-built-reviews | Compare an approved design and a pinned as-built submission | CreateAsBuiltReview | Job | 202 |
| GET | /projects/{project_id}/as-built-reviews | Read completed as-built comparisons | — | AsBuiltReviewPage | 200 |
| GET | /projects/{project_id}/as-built-reviews/{run_id} | Read exact findings and separate reviewer history | — | AsBuiltReviewRun | 200 |
| POST | /projects/{project_id}/as-built-reviews/{run_id}/findings/{finding_id}/notes | Append reviewer handling to an immutable finding | ReviewAsBuiltFinding | AsBuiltReviewRun | 200 |

DWG는 `UploadRequest`와 `SourceVersion`의 보관 형식이다. 변환한 DXF를 `ImportRequest.cad_mode=instances`로 반입하면 `ImportResult`에서 판독 통계와 검수한 수량표 행을 조회할 수 있다. `MappingProfile`에서 레이어와 객체별 선택 조건, 증거 위치, 선택한 카탈로그 참조를 지정한다. `SourceManifest.cad_bundle_ids`가 승인한 도면 간 참조 묶음을 고정하고, `SceneEntity.cad_instance`가 객체의 CAD 심벌을 가리킨다. 분석용 장면 형상은 기존 `SceneGeometry`에서 조회한다. `QuantityRow.cad_measured_areas`는 식재 경계별 면적을 제공한다. [계약 생성과 검증](../docs/contract-generation.md)

### 동일 과업 비교 실험

| Method | Path | 목적 | Request | Response | HTTP |
|---|---|---|---|---|---|
| GET | /projects/{project_id}/benchmarks | List visible matched-task periods | — | BenchmarkPage | 200 |
| POST | /projects/{project_id}/benchmarks | Seal sources and start a participant period | CreateBenchmark | BenchmarkRun | 201 |
| GET | /projects/{project_id}/benchmarks/{run_id} | Read the trial with its raw observations | — | BenchmarkRun | 200 |
| GET | /projects/{project_id}/benchmarks/{run_id}/raw | Download the reproducible trial record as JSON | — | BenchmarkRun | 200 |
| GET | /projects/{project_id}/benchmarks/{run_id}/files/{filename} | Download a source from the frozen study inputs | — | binary | 200 |
| POST | /projects/{project_id}/benchmarks/{run_id}/observations | Append a timed task attempt | CreateBenchmarkObservation | BenchmarkObservation | 201 |
| POST | /projects/{project_id}/benchmarks/{run_id}/finish | Seal the run and score it against the pinned answer key | FinishBenchmark | BenchmarkRun | 200 |
