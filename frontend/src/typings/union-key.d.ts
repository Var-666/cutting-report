/** The union key namespace */
declare namespace UnionKey {
  /** Theme scheme */
  type ThemeScheme = 'light' | 'dark' | 'auto';

  /**
   * The layout mode
   *
   * - vertical: the vertical menu in left
   * - horizontal: the horizontal menu in top
   * - vertical-mix: two vertical mixed menus in left
   * - top-hybrid-sidebar-first: the vertical first level menus in left and horizontal child level menus in top
   * - top-hybrid-header-first: the horizontal first level menus in top and vertical child level menus in left
   */
  type ThemeLayoutMode =
    | 'vertical'
    | 'horizontal'
    | 'vertical-mix'
    | 'vertical-hybrid-header-first'
    | 'top-hybrid-sidebar-first'
    | 'top-hybrid-header-first';

  /**
   * The scroll mode when content overflow
   *
   * - wrapper: the wrapper component's root element overflow
   * - content: the content component overflow
   */
  type ThemeScrollMode = import('../vendor/soybean-admin/types').LayoutScrollMode;

  /** Page animate mode */
  type ThemePageAnimateMode = 'fade' | 'fade-slide' | 'fade-bottom' | 'fade-scale' | 'zoom-fade' | 'zoom-out' | 'none';

  /**
   * Tab mode
   *
   * - chrome: chrome style
   * - button: button style
   */
  type ThemeTabMode = import('../vendor/soybean-admin/materials/types').PageTabMode;
}
