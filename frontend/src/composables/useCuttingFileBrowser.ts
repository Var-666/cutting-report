import type { Ref } from 'vue'
import type { CuttingCatalog, CuttingFile, CuttingProject, CuttingStatus } from '../types/cutting'
import { computed, ref } from 'vue'
import { listCuttingProjects, listCuttingCatalogs, listCuttingFiles } from '../api/dispatch'
import { cuttingFileKey as fileKey } from '../utils/cuttingDispatchBatch'
import { toError } from '../utils/errors'

export interface FileBrowserScope {
  projectId: string
  catalogId?: string
  keyword?: string
  format?: string
  page?: number
}

export function useCuttingFileBrowser({ pageActive, systemStatus, isDispatching, initialScope, rememberScope, notice, showNotice }: {
  pageActive: Ref<boolean>
  systemStatus: Ref<CuttingStatus | null>
  isDispatching: () => boolean
  initialScope: FileBrowserScope
  rememberScope: (scope: FileBrowserScope) => void
  notice: Ref<string>
  showNotice: (message: string, type?: string) => void
}) {
  const isPageActive = () => pageActive.value
  const canPush = () => systemStatus.value?.can_push === true
  let querySequence = 0
  let directoryController: AbortController | null = null
  let failedFileQuery: { page: number; keyword: string; format: string; force: boolean; withFormats: boolean } | undefined
  const projectsLoaded = ref(false)

  function beginDirectoryRequest() {
    selectingAll.value = false
    loading.value = false
    directoryController?.abort()
    directoryController = new AbortController()
    return directoryController.signal
  }
  const rows = ref<CuttingFile[]>([])
  const selectedFiles = ref(new Map<string, CuttingFile>())
  const catalogSelectionRows = ref<CuttingFile[] | null>(null)
  const selectingAll = ref(false)
  const loading = ref(false)
  const page = ref(1)
  const requestedPage = ref(1)
  const pageSize = 10
  const total = ref(0)
  const projectOptions = ref<CuttingProject[]>([])
  const projectSearch = ref('')
  const projectSuggestions = computed(() => {
    const keyword = (projectSearch.value || '').trim().toLocaleLowerCase()
    return projectOptions.value
      .map((project) => ({ value: String(project.project_id), displayLabel: `${project.project_name}${project.ship_no ? ` · ${project.ship_no}` : ''}` }))
      .filter((option) => option.displayLabel.toLocaleLowerCase().includes(keyword))
  })
  const selectedProjectId = ref(initialScope.projectId)
  const projects = computed(() => {
    const selected = projectOptions.value.find((project) => String(project.project_id) === selectedProjectId.value)
    return selected ? [selected] : []
  })
  const catalogTree = ref<CuttingCatalog[]>([])
  const fileKeyword = ref('')
  const appliedFileKeyword = ref('')
  const appliedFileFormat = ref('')
  const fileFormats = ref<string[]>([])
  const fileError = ref('')
  const selectedProject = ref<CuttingProject | null>(null)
  const selectedCatalog = ref<CuttingCatalog | null>(null)
  const projectExpanded = ref(false)
  const expandedCatalogIds = ref(new Set<string>())
  const projectLoading = ref(false)
  const catalogLoading = ref(false)
  const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
  const selectableRows = computed(() => (catalogSelectionRows.value ?? rows.value).filter((row) => row.path_available && systemStatus.value?.can_push))
  const allCatalogFilesSelected = computed(() => (
    (catalogSelectionRows.value !== null || total.value <= rows.value.length)
    && selectableRows.value.length > 0
    && selectableRows.value.every((row) => selectedFiles.value.has(fileKey(row)))
  ))
  const someCatalogFilesSelected = computed(() => (
    !allCatalogFilesSelected.value
    && selectedFiles.value.size > 0
  ))
  const selectedPath = computed(() => {
    if (!selectedProject.value) return '请选择项目和目录'
    const catalog = selectedCatalog.value
    return catalog ? `${selectedProject.value.project_name} / ${catalogPath(catalog)}` : selectedProject.value.project_name
  })

  function alreadySelectedDocument(files: Map<string, CuttingFile>, file: CuttingFile) {
    return [...files.values()].some((selected) => String(selected.document_id) === String(file.document_id))
  }

  function clearSelectedFiles() {
    if (selectingAll.value) {
      querySequence += 1
      directoryController?.abort()
      selectingAll.value = false
      loading.value = false
    }
    catalogSelectionRows.value = null
    selectedFiles.value = new Map()
  }

  function setFileSelected(file: CuttingFile, selected: boolean) {
    const next = new Map(selectedFiles.value)
    const key = fileKey(file)
    if (selected && !next.has(key) && next.size >= 100) {
      showNotice('已达 100 项上限，请先取消部分文件后再选择。', 'error')
      return
    }
    if (selected && !next.has(key) && alreadySelectedDocument(next, file)) {
      showNotice('同一 PDM 文件只能选择一个版本，请先取消已选版本。', 'error')
      return
    }
    if (selected) next.set(key, file)
    else next.delete(key)
    selectedFiles.value = next
  }

  async function toggleCatalogFiles(selected: boolean) {
    if (loading.value || isDispatching() || !canPush() || !selectedProject.value || !selectedCatalog.value) return
    const sequence = ++querySequence
    const signal = beginDirectoryRequest()
    loading.value = true
    selectingAll.value = true
    try {
      if (catalogSelectionRows.value === null) {
        let files = rows.value
        if (total.value > rows.value.length) {
          files = []
          let filePage = 1
          let fileTotal = total.value
          do {
            const data = await listCuttingFiles({
              projectId: selectedProject.value.project_id,
              catalogId: selectedCatalog.value.catalog_id,
              keyword: appliedFileKeyword.value,
              fileFormat: appliedFileFormat.value,
              page: filePage,
              pageSize: 100,
            }, { signal, force: true })
            if (signal.aborted || !isPageActive() || sequence !== querySequence) return
            if (!data.items.length && files.length < data.total) throw new Error('文件列表发生变化，请重新查询后全选。')
            files.push(...data.items)
            fileTotal = data.total
            filePage += 1
          } while ((filePage - 1) * 100 < fileTotal)
          const currentKeys = new Set(files.map(fileKey))
          if ([...rows.value, ...selectedFiles.value.values()].some(file => !currentKeys.has(fileKey(file)))) {
            throw new Error('文件清单已更新，请点击查询后重新全选。')
          }
          total.value = files.length
          page.value = Math.min(page.value, totalPages.value)
          rows.value = files.slice((page.value - 1) * pageSize, page.value * pageSize)
        }
        catalogSelectionRows.value = files
      }
      if (!canPush()) return
      const next = new Map(selectedFiles.value)
      let skipped = 0
      for (const file of selectableRows.value) {
        const key = fileKey(file)
        if (!selected) {
          next.delete(key)
        } else if (!next.has(key) && next.size < 100) {
          if (alreadySelectedDocument(next, file)) skipped += 1
          else next.set(key, file)
        } else if (!next.has(key)) {
          skipped += 1
        }
      }
      selectedFiles.value = next
      if (skipped) showNotice(`另有 ${skipped} 项因已达 100 项上限或文件版本重复而未选中，请取消部分文件或已选版本后再选择。`, 'error')
    } catch (caught) {
      const error = toError(caught)
      if (error.name !== 'AbortError' && sequence === querySequence) showNotice(`全选失败：${error.message}`, 'error')
    } finally {
      if (sequence === querySequence) {
        loading.value = false
        selectingAll.value = false
      }
    }
  }

  function catalogPath(node: CuttingCatalog) {
    const names = [node.title]
    const byId = new Map<string, CuttingCatalog>()
    const visit = (items: CuttingCatalog[]): void => items.forEach((item) => { byId.set(String(item.catalog_id), item); visit(item.children || []) })
    visit(catalogTree.value)
    let parent = byId.get(String(node.parent_id))
    const seen = new Set([String(node.catalog_id)])
    while (parent && !seen.has(String(parent.catalog_id))) {
      names.unshift(parent.title)
      seen.add(String(parent.catalog_id))
      parent = byId.get(String(parent.parent_id))
    }
    return names.join(' / ')
  }

  function expandCatalog(node: CuttingCatalog) {
    const next = new Set(expandedCatalogIds.value)
    const key = String(node.catalog_id)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    expandedCatalogIds.value = next
  }

  function resetCatalog() {
    selectedCatalog.value = null
    rows.value = []
    total.value = 0
    page.value = 1
    fileKeyword.value = ''
    appliedFileKeyword.value = ''
    appliedFileFormat.value = ''
    fileFormats.value = []
    fileError.value = ''
    failedFileQuery = undefined
    clearSelectedFiles()
  }

  function saveAppliedScope() {
    if (!selectedCatalog.value) return
    rememberScope({
      projectId: selectedProjectId.value, catalogId: String(selectedCatalog.value.catalog_id),
      keyword: appliedFileKeyword.value, format: appliedFileFormat.value, page: page.value,
    })
  }

  function findCatalogPath(items: CuttingCatalog[], id: string): CuttingCatalog[] {
    for (const item of items) {
      if (String(item.catalog_id) === id) return [item]
      const children = findCatalogPath(item.children || [], id)
      if (children.length) return [item, ...children]
    }
    return []
  }

  async function restoreCatalog(scope: FileBrowserScope) {
    const path = findCatalogPath(catalogTree.value, scope.catalogId || '')
    const node = path.at(-1)
    if (node) {
      expandedCatalogIds.value = new Set([...expandedCatalogIds.value, ...path.map(item => String(item.catalog_id))])
      await selectCatalog(node, scope)
      return
    }
    resetCatalog()
    rememberScope({ projectId: selectedProjectId.value })
    if (scope.catalogId) showNotice('链接中的目录不可用，请重新选择目录。', 'error')
  }

  async function loadProjects(scope = initialScope) {
    const sequence = ++querySequence
    const signal = beginDirectoryRequest()
    projectLoading.value = true
    let projectToOpen = null
    try {
      const data = await listCuttingProjects('', 1000, { signal })
      if (signal.aborted || !isPageActive() || sequence !== querySequence) return
      projectOptions.value = data.items
      projectsLoaded.value = true
      projectToOpen = projectOptions.value.find(
        (project) => String(project.project_id) === scope.projectId,
      ) ?? projectOptions.value.at(0) ?? null
      selectedProjectId.value = projectToOpen ? String(projectToOpen.project_id) : ''
      selectedProject.value = null
      resetCatalog()
      projectExpanded.value = false
      catalogTree.value = []
      expandedCatalogIds.value = new Set()
      notice.value = ''
    } catch (caught) {
      const error = toError(caught)
      if (error.name !== 'AbortError' && sequence === querySequence) showNotice(error.message, 'error')
      return
    } finally {
      if (sequence === querySequence) projectLoading.value = false
    }
    if (!isPageActive() || sequence !== querySequence) return
    if (projectToOpen) await selectProject(projectToOpen, scope.projectId === selectedProjectId.value ? scope : undefined)
    else rememberScope({ projectId: '' })
  }

  async function restoreScope(scope: FileBrowserScope) {
    if (!projectsLoaded.value) return loadProjects(scope)
    const project = projectOptions.value.find(item => String(item.project_id) === scope.projectId) ?? projectOptions.value.at(0)
    if (!project) return
    const projectId = String(project.project_id)
    await selectProject(project, projectId === scope.projectId ? scope : { projectId })
  }

  async function openSelectedProject(projectId = selectedProjectId.value) {
    const project = projectOptions.value.find((item) => String(item.project_id) === projectId)
    if (project) await selectProject(project)
  }

  async function selectProject(project: CuttingProject, scope?: FileBrowserScope) {
    if (selectedProject.value?.project_id === project.project_id && catalogTree.value.length) {
      projectExpanded.value = true
      if (scope) {
        beginDirectoryRequest()
        querySequence += 1
        await restoreCatalog(scope)
      }
      return
    }
    const sequence = ++querySequence
    const signal = beginDirectoryRequest()
    selectedProjectId.value = String(project.project_id)
    if (!scope?.catalogId) rememberScope({ projectId: selectedProjectId.value })
    selectedProject.value = project
    projectExpanded.value = true
    resetCatalog()
    catalogTree.value = []
    expandedCatalogIds.value = new Set()
    catalogLoading.value = true
    let catalogLoaded = false
    try {
      const data = await listCuttingCatalogs(project.project_id, { signal })
      if (signal.aborted || !isPageActive() || sequence !== querySequence) return
      let roots = data.tree
      // PDM may repeat the project itself as a catalog root. The project is
      // already the first visible node, so begin with its real child folders.
      if (roots.length === 1 && roots[0].children?.length
          && roots[0].is_project_root !== false
          && String(roots[0].title || '').trim() === String(project.project_name || '').trim()) {
        roots = roots[0].children
      }
      catalogTree.value = roots
      expandedCatalogIds.value = new Set(roots.map((item) => String(item.catalog_id)))
      notice.value = ''
      catalogLoaded = true
    } catch (caught) {
      const error = toError(caught)
      if (error.name !== 'AbortError' && sequence === querySequence) showNotice(error.message, 'error')
    } finally {
      if (sequence === querySequence) catalogLoading.value = false
    }
    if (scope?.catalogId && catalogLoaded && !signal.aborted && sequence === querySequence && isPageActive()) await restoreCatalog(scope)
  }

  function toggleProject(project: CuttingProject) {
    if (selectedProject.value?.project_id !== project.project_id || !catalogTree.value.length) {
      return selectProject(project)
    }
    projectExpanded.value = !projectExpanded.value
  }

  async function selectCatalog(node: CuttingCatalog, scope?: FileBrowserScope) {
    resetCatalog()
    selectedCatalog.value = node
    if (node.children?.length && !expandedCatalogIds.value.has(String(node.catalog_id))) expandCatalog(node)
    if (!scope) rememberScope({ projectId: selectedProjectId.value, catalogId: String(node.catalog_id) })
    fileKeyword.value = scope?.keyword ?? ''
    await loadFiles(scope?.page ?? 1, fileKeyword.value, scope?.format ?? '', false, true)
  }

  async function applyFileSearch() {
    await loadFiles(1, fileKeyword.value.trim(), appliedFileFormat.value, true)
  }

  async function applyFileFormat(format: string) {
    await loadFiles(1, appliedFileKeyword.value, format, true)
  }

  async function retryFileLoad() {
    if (!failedFileQuery) return
    const { page, keyword, format, force, withFormats } = failedFileQuery
    await loadFiles(page, keyword, format, force, withFormats)
  }

  async function loadFiles(targetPage = 1, keyword = appliedFileKeyword.value, format = appliedFileFormat.value, force = false, withFormats = false) {
    selectingAll.value = false
    if (!selectedProject.value || !selectedCatalog.value) return
    const sequence = ++querySequence
    const signal = beginDirectoryRequest()
    loading.value = true
    requestedPage.value = targetPage
    fileError.value = ''
    failedFileQuery = undefined
    try {
      const query = {
        projectId: selectedProject.value.project_id,
        catalogId: selectedCatalog.value.catalog_id,
        keyword,
        fileFormat: format,
        page: targetPage,
        pageSize,
      }
      const [data, firstPage] = await Promise.all([
        listCuttingFiles(query, { signal, force }),
        withFormats && targetPage > 1 ? listCuttingFiles({ ...query, page: 1 }, { signal }) : null,
      ])
      if (signal.aborted || !isPageActive() || sequence !== querySequence) return
      const lastPage = Math.max(1, Math.ceil(data.total / pageSize))
      if (targetPage > lastPage) {
        await loadFiles(lastPage, keyword, format, force, withFormats)
        return
      }
      if (force || keyword !== appliedFileKeyword.value || format !== appliedFileFormat.value) clearSelectedFiles()
      rows.value = data.items
      total.value = data.total
      page.value = targetPage
      appliedFileKeyword.value = keyword
      appliedFileFormat.value = format
      if (targetPage === 1 || firstPage) fileFormats.value = (firstPage ?? data).file_formats ?? []
      notice.value = ''
      saveAppliedScope()
    } catch (caught) {
      const error = toError(caught)
      if (error.name !== 'AbortError' && sequence === querySequence) {
        failedFileQuery = { page: targetPage, keyword, format, force, withFormats }
        fileError.value = error.message
      }
    } finally {
      if (sequence === querySequence) loading.value = false
    }
  }

  async function changePage(nextPage: number) {
    if (loading.value || nextPage < 1 || nextPage > totalPages.value || nextPage === page.value) return
    if (catalogSelectionRows.value) {
      rows.value = catalogSelectionRows.value.slice((nextPage - 1) * pageSize, nextPage * pageSize)
      page.value = nextPage
      saveAppliedScope()
      return
    }
    await loadFiles(nextPage)
  }

  async function refreshVisibleFileStatuses() {
    if (!selectedProject.value || !selectedCatalog.value || !isPageActive()) return
    const sequence = querySequence
    const data = await listCuttingFiles({
      projectId: selectedProject.value.project_id,
      catalogId: selectedCatalog.value.catalog_id,
      keyword: appliedFileKeyword.value,
      fileFormat: appliedFileFormat.value,
      page: page.value,
      pageSize,
    }, { force: true })
    if (!isPageActive() || sequence !== querySequence) return
    const statuses = new Map(data.items.map((row) => [fileKey(row), row.dispatch_status]))
    rows.value = rows.value.map((row) => statuses.has(fileKey(row))
      ? { ...row, dispatch_status: statuses.get(fileKey(row)) }
      : row)
  }

  function pauseDirectory() {
    querySequence += 1
    selectingAll.value = false
    directoryController?.abort()
    directoryController = null
    loading.value = false
    projectLoading.value = false
    catalogLoading.value = false
  }

  return { rows, selectedFiles, selectingAll, loading, page, requestedPage, pageSize, total, projectOptions, projectSearch, projectSuggestions, projects, catalogTree, fileKeyword, appliedFileKeyword, appliedFileFormat, fileFormats, fileError, selectedProject, selectedCatalog, projectExpanded, expandedCatalogIds, projectLoading, catalogLoading, allCatalogFilesSelected, someCatalogFilesSelected, selectedPath, clearSelectedFiles, setFileSelected, toggleCatalogFiles, expandCatalog, loadProjects, restoreScope, openSelectedProject, selectProject, toggleProject, selectCatalog, applyFileSearch, applyFileFormat, retryFileLoad, loadFiles, changePage, refreshVisibleFileStatuses, projectsLoaded, pauseDirectory }
}
