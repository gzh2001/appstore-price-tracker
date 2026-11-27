<template>
  <div class="shell">
    <a class="skip-link" href="#main">跳到主要内容</a>
    <header class="topbar">
      <NuxtLink to="/" class="brand">App Store Price Tracker</NuxtLink>
      <button
        class="menu-toggle"
        type="button"
        :aria-expanded="menuOpen"
        aria-controls="site-nav"
        @click="menuOpen = !menuOpen"
      >
        {{ menuOpen ? '收起菜单' : '菜单' }}
      </button>
      <nav id="site-nav" class="nav" :class="{ 'nav--open': menuOpen }" aria-label="主导航">
        <NuxtLink to="/" class="nav__link" exact-active-class="nav__link--active" @click="menuOpen = false">
          价格查询
        </NuxtLink>
        <NuxtLink
          to="/tasks"
          class="nav__link"
          :class="{ 'nav__link--active': route.path.startsWith('/tasks') }"
          @click="menuOpen = false"
        >
          查询任务
        </NuxtLink>
      </nav>
    </header>
    <main id="main" class="page" tabindex="-1">
      <slot />
    </main>
  </div>
</template>

<script setup lang="ts">
const route = useRoute()
const menuOpen = ref(false)
</script>

<style scoped>
.shell {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
}

.skip-link {
  position: absolute;
  left: var(--space-2);
  top: -100px;
  background: var(--color-card);
  padding: var(--space-2) var(--space-3);
  border-radius: var(--radius);
  z-index: 100;
}

.skip-link:focus {
  top: var(--space-2);
}

.topbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-2) var(--space-6);
  padding: var(--space-3) var(--space-4);
  background: var(--color-card);
  border-bottom: 1px solid var(--color-border);
}

.brand {
  font-weight: 600;
  text-decoration: none;
  color: var(--color-text);
}

.nav {
  display: flex;
  gap: var(--space-2);
}

.nav__link {
  padding: var(--space-1) var(--space-3);
  border-radius: 6px;
  text-decoration: none;
  color: var(--color-text);
}

.nav__link--active {
  color: var(--color-primary);
  background: rgb(37 99 235 / 0.1);
  font-weight: 600;
}

.menu-toggle {
  display: none;
}

main {
  flex: 1;
}

@media (max-width: 767px) {
  .topbar {
    position: relative;
  }

  .menu-toggle {
    display: inline-block;
    margin-left: auto;
    padding: var(--space-1) var(--space-3);
    border: 1px solid var(--color-border);
    border-radius: 6px;
    background: var(--color-card);
    color: var(--color-text);
    font: inherit;
  }

  .nav {
    display: none;
    flex-basis: 100%;
    flex-direction: column;
  }

  .nav--open {
    display: flex;
  }
}
</style>
