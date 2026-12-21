/** The storage namespace */
declare namespace StorageType {
  interface Session {
    /** The theme color */
    themeColor: string;
  }

  interface Local {
    /** The i18n language */
    lang: App.I18n.LangType;
    darkMode: boolean;
    colorMode: 'light' | 'dark' | 'auto';
    themeSettings: { themeScheme?: 'light' | 'dark' | 'auto' };
  }
}
