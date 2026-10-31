/**
 * WorkspaceView 的数据流层。
 * 导航数据、图片池和轮播节奏都集中在这里，View 只绑定导出的数据与纯函数。
 */

const galleryModules = import.meta.glob('../assets/img/*.{png,jpg,jpeg,webp}', {
  eager: true,
  import: 'default',
})

/** 每张图展示时长，以及翻转单程时长（翻出 / 翻入各一次）。 */
export const GALLERY_INTERVAL = 7000
export const GALLERY_FLIP_DURATION = 300

/**
 * 把 assets/img 下的图片整理成稳定列表。
 * 排序按路径字典序，保证每次构建和刷新顺序一致。
 */
export const galleryImages = Object.entries(galleryModules)
  .sort(([pathA], [pathB]) => pathA.localeCompare(pathB, 'en'))
  .map(([path, url], index) => ({
    id: index,
    name: (path.split('/').pop() || `image-${index}`).replace(/\.[^.]+$/, ''),
    url,
  }))

export const workspaceNavGroups = [
  {
    label: '工作区',
    items: [
      { key: 'overview', label: '概览', route: 'workspace-overview' },
      { key: 'kits', label: '套件库', route: 'workspace-kits' },
      { key: 'inbox', label: '未分配池', route: 'workspace-inbox' },
      { key: 'detection', label: '开始检测', route: 'workspace-detection' },
      { key: 'annotate', label: '标注查看', route: 'workspace-annotate' },
    ],
  },
  {
    label: '系统',
    items: [
      { key: 'reports', label: '检测报告', route: 'workspace-reports' },
      { key: 'system', label: '系统状态', route: 'workspace-system' },
    ],
  },
]

/** 取下标对应的图片；越界时回绕，没有图片时返回 null。 */
export function galleryImageAt(index, images = galleryImages) {
  if (!images.length) return null
  const normalized = ((index % images.length) + images.length) % images.length
  return images[normalized]
}

/** 循环自增，供定时器推进。 */
export function nextGalleryIndex(index, images = galleryImages) {
  if (!images.length) return 0
  return (index + 1) % images.length
}
