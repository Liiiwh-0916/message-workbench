<template>
  <div class="app-shell">
    <slot name="sidebar" />
    <div class="app-main">
      <header class="app-topbar">
        <slot name="topbar" />
      </header>
      <div class="app-content">
        <slot />
      </div>
    </div>
  </div>
</template>
