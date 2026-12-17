function themeOptions<K extends string>(labels: Record<K, App.I18n.I18nKey>) {
  return (Object.keys(labels) as K[]).map(value => ({ value, label: labels[value] }));
}

export const themeSchemes: Record<UnionKey.ThemeScheme, { label: App.I18n.I18nKey; icon: string }> = {
  light: { label: 'theme.appearance.themeScheme.light', icon: 'material-symbols:sunny' },
  dark: { label: 'theme.appearance.themeScheme.dark', icon: 'material-symbols:nightlight-rounded' },
  auto: { label: 'theme.appearance.themeScheme.auto', icon: 'material-symbols:hdr-auto' }
};

export const themeLayoutModeLabels: Record<UnionKey.ThemeLayoutMode, App.I18n.I18nKey> = {
  vertical: 'theme.layout.layoutMode.vertical',
  'vertical-mix': 'theme.layout.layoutMode.vertical-mix',
  'vertical-hybrid-header-first': 'theme.layout.layoutMode.vertical-hybrid-header-first',
  horizontal: 'theme.layout.layoutMode.horizontal',
  'top-hybrid-sidebar-first': 'theme.layout.layoutMode.top-hybrid-sidebar-first',
  'top-hybrid-header-first': 'theme.layout.layoutMode.top-hybrid-header-first'
};

export const themeScrollModeOptions = themeOptions<UnionKey.ThemeScrollMode>({
  wrapper: 'theme.layout.content.scrollMode.wrapper',
  content: 'theme.layout.content.scrollMode.content'
});

export const themeTabModeOptions = themeOptions<UnionKey.ThemeTabMode>({
  chrome: 'theme.layout.tab.mode.chrome',
  button: 'theme.layout.tab.mode.button',
  slider: 'theme.layout.tab.mode.slider'
});

export const themePageAnimationModeOptions = themeOptions<UnionKey.ThemePageAnimateMode>({
  'fade-slide': 'theme.layout.content.page.mode.fade-slide',
  fade: 'theme.layout.content.page.mode.fade',
  'fade-bottom': 'theme.layout.content.page.mode.fade-bottom',
  'fade-scale': 'theme.layout.content.page.mode.fade-scale',
  'zoom-fade': 'theme.layout.content.page.mode.zoom-fade',
  'zoom-out': 'theme.layout.content.page.mode.zoom-out',
  none: 'theme.layout.content.page.mode.none'
});

export const watermarkTimeFormatOptions = [
  'YYYY-MM-DD HH:mm', 'YYYY-MM-DD HH:mm:ss', 'YYYY/MM/DD HH:mm', 'YYYY/MM/DD HH:mm:ss',
  'HH:mm', 'HH:mm:ss', 'MM-DD HH:mm',
].map(value => ({ label: value, value }));
